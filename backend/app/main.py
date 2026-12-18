import asyncio
import contextlib
import logging
import re
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from typing import Literal
from urllib.parse import quote
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from . import auth, db, providers, storage, insights
from .config import settings
from .realtime import stream_session, broadcast_translations, queue_translation, background_translations, background_speakers
from .worker import run_worker, translate_task, translation_locks

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
# HTTPX request logging could expose signed audio URLs.
logging.getLogger('httpx').setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app):
    db.initialize()
    worker = asyncio.create_task(run_worker())
    app.state.worker = worker
    app.state.translations = set()
    yield
    worker.cancel()
    await asyncio.gather(worker, return_exceptions=True)
    for job in app.state.translations:
        job.cancel()
    await asyncio.gather(*app.state.translations, return_exceptions=True)
    jobs = list(background_translations.values())
    for job in jobs:
        job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    speaker_jobs = list(background_speakers)
    for job in speaker_jobs:
        job.cancel()
    await asyncio.gather(*speaker_jobs, return_exceptions=True)
    await providers.close_http_clients()


app = FastAPI(title='听序 API', version='1.0.0', lifespan=lifespan, docs_url='/api/docs' if settings().app_env == 'development' else None, openapi_url='/api/openapi.json' if settings().app_env == 'development' else None, redoc_url=None)


@app.middleware('http')
async def origin_guard(request: Request, call_next):
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        origins = settings().allowed_origins
        # Required even for login to prevent login CSRF. CLI clients must send Origin too.
        if request.headers.get('origin', '') not in origins:
            return JSONResponse({'detail': '请求来源不被允许，请从本站页面重试。'}, status_code=403)
        size = request.headers.get('content-length')
        if size and (not size.isdecimal() or int(size) > 2 * 1024 * 1024):
            return JSONResponse({'detail': '请求过大。音频应直接上传至 OSS。'}, status_code=413)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = 'no-store'
    return response


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r'^[A-Za-z0-9_\-\u4e00-\u9fff]+$')
    password: str = Field(min_length=8, max_length=128)


@app.get('/api/health')
def health():
    db.one('SELECT 1')
    if getattr(app.state, 'worker', None) and app.state.worker.done():
        raise HTTPException(503, '后台调度服务需要重启。')
    return {'status': 'ok'}


@app.get('/api/capabilities')
def capabilities():
    from . import audio_restore
    config = settings()
    return {'upload': config.upload_ready, 'realtime': config.realtime_ready, 'translation': config.translation_ready,
            'insights': config.insights_ready, 'insights_min_seconds': config.insights_min_seconds,
            'diarization': config.diarization_ready,
            'audio_restore': config.upload_ready and audio_restore.restore_ready(),
            'realtime_diarization': config.realtime_diarization_ready,
            'realtime_diarization_source': 'local_voice_embedding',
            'realtime_manual_speakers': config.realtime_ready,
            'timestamps': config.asr_protocol == 'dashscope_file' and config.asr_supports_timestamps,
            'model_name': config.asr_model_name, 'max_file_mb': config.max_file_mb, 'max_duration_minutes': config.max_duration_minutes,
            'realtime_max_minutes': config.realtime_max_minutes, 'demo': False}


@app.post('/api/auth/register', status_code=201)
def register(data: Credentials, request: Request, response: Response):
    auth.rate_limit(request)
    user = {'id': uuid.uuid4().hex, 'username': data.username}
    password_hash = auth.hash_password(data.password)
    try:
        db.execute('INSERT INTO users VALUES(?,?,?,?)', (user['id'], data.username, password_hash, time.time()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, '这个用户名已被使用，请换一个。')
    auth.new_session(user, response)
    return user


@app.post('/api/auth/login')
def login(data: Credentials, request: Request, response: Response):
    auth.rate_limit(request)
    found = db.one('SELECT * FROM users WHERE username=?', (data.username,))
    dummy = 'scrypt$' + '00' * 16 + '$' + '00' * 64
    matches = auth.check_password(data.password, found['password_hash'] if found else dummy)
    if not found or not matches:
        raise HTTPException(401, '用户名或密码不正确，请重新输入。')
    user = {'id': found['id'], 'username': found['username']}
    # Rotate the current browser session on login.
    auth_token = request.cookies.get(auth.COOKIE)
    if auth_token:
        db.execute('DELETE FROM sessions WHERE token_hash=?', (auth.token_hash(auth_token),))
    auth.new_session(user, response)
    return user


@app.get('/api/auth/me')
def me(user=Depends(auth.current_user)):
    return user


@app.post('/api/auth/logout', status_code=204)
def logout(request: Request, response: Response):
    token = request.cookies.get(auth.COOKIE)
    if token:
        db.execute('DELETE FROM sessions WHERE token_hash=?', (auth.token_hash(token),))
    response.delete_cookie(auth.COOKIE, path='/', secure=settings().cookie_secure, httponly=True, samesite='lax')


def owned(task_id, user):
    row = db.one('SELECT * FROM tasks WHERE id=? AND user_id=?', (task_id, user['id']))
    if not row:
        raise HTTPException(404, '没有找到这份记录。')
    return row


def serialize_many(rows):
    if not rows:
        return []
    task_ids = [row['id'] for row in rows]
    placeholders = ','.join('?' * len(task_ids))
    with db.connect() as conn:
        agg_rows = conn.execute(
            f"""SELECT task_id,
                       COUNT(*) AS n,
                       COUNT(start_ms) AS starts,
                       COUNT(end_ms) AS ends,
                       COUNT(DISTINCT CASE WHEN speaker IS NOT NULL AND speaker != '' THEN speaker END) AS speaker_count
                FROM segments WHERE task_id IN ({placeholders}) GROUP BY task_id""",
            task_ids,
        ).fetchall()
    agg = {row['task_id']: row for row in agg_rows}
    items = []
    for row in rows:
        result = {key: row[key] for key in ('id', 'title', 'kind', 'status', 'language', 'display_mode', 'speakers', 'duration', 'created_at', 'finished_at', 'error', 'revision')}
        result['restore_audio'] = bool(row.get('restore_audio'))
        result['has_audio'] = bool(row['upload_id'])
        summary = agg.get(row['id'])
        result['has_timestamps'] = bool(summary and summary['n'] > 0 and summary['n'] == summary['starts'] == summary['ends'])
        result['speaker_count'] = (summary['speaker_count'] or None) if (row['speakers'] != 'none' and summary) else None
        items.append(result)
    return items


def serialize(row, detail=False):
    result = {key: row[key] for key in ('id', 'title', 'kind', 'status', 'language', 'display_mode', 'speakers', 'duration', 'created_at', 'finished_at', 'error', 'revision')}
    result['restore_audio'] = bool(row.get('restore_audio'))
    result['has_audio'] = bool(row['upload_id'])
    timing = db.one('SELECT COUNT(*) n,COUNT(start_ms) starts,COUNT(end_ms) ends FROM segments WHERE task_id=?', (row['id'],))
    result['has_timestamps'] = timing['n'] > 0 and timing['n'] == timing['starts'] == timing['ends']
    result['speaker_count'] = (db.one("SELECT COUNT(DISTINCT speaker) n FROM segments WHERE task_id=? AND speaker IS NOT NULL AND speaker!=''", (row['id'],))['n'] or None) if row['speakers'] != 'none' else None
    if detail:
        result['segments'] = db.all_rows('SELECT * FROM segments WHERE task_id=? ORDER BY position', (row['id'],))
        show_insights = row['kind'] == 'file' or (row['kind'] == 'realtime' and row['status'] == 'succeeded')
        result['insights'] = insights.view(row['id']) if show_insights else None
    return result


def quota(conn, user_id, seconds):
    # UTC+8 calendar day, independent of host timezone. Usage survives task deletion.
    now = time.time()
    today = int((now + 8 * 3600) // 86400) * 86400 - 8 * 3600
    usage = conn.execute('SELECT COUNT(*),COALESCE(SUM(seconds),0) FROM usage_events WHERE user_id=? AND created_at>=?', (user_id, today)).fetchone()
    if usage[0] >= settings().daily_task_limit or usage[1] + seconds > settings().daily_audio_minutes * 60:
        raise HTTPException(429, '已达到今日转写任务或时长额度，请明天再试。')
    pending = conn.execute("SELECT COUNT(*) FROM tasks WHERE user_id=? AND status IN ('queued','submitting','processing','recording')", (user_id,)).fetchone()[0]
    if pending >= settings().max_pending_tasks:
        raise HTTPException(429, '进行中的任务较多，请等待完成后再创建。')


class UploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    size: int = Field(gt=0)


@app.post('/api/uploads/presign')
def presign(data: UploadRequest, user=Depends(auth.current_user)):
    if not settings().upload_ready:
        raise HTTPException(503, '上传转写服务尚未配置，请联系管理员。')
    extension = data.filename.rsplit('.', 1)[-1].lower()
    if extension not in ('mp3', 'wav', 'm4a') or data.size > settings().max_file_mb * 1024 ** 2:
        raise HTTPException(422, '文件格式或大小不符合要求。')
    with db.connect() as conn:
        quota(conn, user['id'], 0)
        outstanding = conn.execute('SELECT COUNT(*) FROM uploads WHERE user_id=? AND confirmed=0', (user['id'],)).fetchone()[0]
        if outstanding >= 10:
            raise HTTPException(429, '未完成的上传较多，请等待旧上传清理后重试。')
    upload_id = uuid.uuid4().hex
    key = f"users/{user['id']}/{upload_id}.{extension}"
    try:
        url, headers = storage.upload_ticket(key, extension)
    except Exception:
        raise HTTPException(502, '无法生成音频上传凭证，请检查 OSS 配置。')
    db.execute('INSERT INTO uploads(id,user_id,object_key,filename,expected_size,created_at) VALUES(?,?,?,?,?,?)', (upload_id, user['id'], key, data.filename, data.size, time.time()))
    return {'id': upload_id, 'url': url, 'headers': headers}


class TaskSettings(BaseModel):
    language: Literal['zh', 'en', 'mixed'] = 'zh'
    display_mode: Literal['original', 'translation', 'bilingual'] = 'original'


class CreateTask(TaskSettings):
    upload_id: str
    title: str = Field(min_length=1, max_length=200)
    speakers: Literal['auto', 'none', 'one', 'two', 'many'] = 'auto'
    restore_audio: bool = False


def check_mode(mode):
    if mode != 'original' and not settings().translation_ready:
        raise HTTPException(422, '翻译服务尚未配置，请选择仅原文。')


@app.post('/api/tasks', status_code=201)
async def create_task(data: CreateTask, user=Depends(auth.current_user)):
    if not settings().upload_ready:
        raise HTTPException(503, '上传转写服务尚未配置。')
    check_mode(data.display_mode)
    if data.speakers in ('two', 'many'):
        raise HTTPException(422, '指定两人或多人暂未开放，请选择自动识别或单人。')
    if data.speakers == 'auto' and not settings().diarization_ready:
        raise HTTPException(422, '自动识别发言人暂不可用，请选择单人或联系管理员。')
    upload = db.one('SELECT * FROM uploads WHERE id=? AND user_id=? AND confirmed=0', (data.upload_id, user['id']))
    if not upload:
        raise HTTPException(404, '上传不存在或已被使用，请重新上传。')
    if upload['created_at'] < time.time() - 86400:
        raise HTTPException(410, '上传已过期，请重新选择文件。')
    try:
        duration = await asyncio.to_thread(storage.validate_audio, upload['object_key'], upload['expected_size'])
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception:
        raise HTTPException(502, '无法验证已上传音频，请检查 OSS 访问权限后重试。')
    task_id = uuid.uuid4().hex
    with db.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        quota(conn, user['id'], duration)
        if conn.execute('UPDATE uploads SET confirmed=1 WHERE id=? AND confirmed=0', (upload['id'],)).rowcount != 1:
            raise HTTPException(409, '这个音频已提交，请前往历史记录查看。')
        conn.execute('INSERT INTO tasks(id,user_id,upload_id,title,kind,language,display_mode,speakers,restore_audio,status,duration,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (task_id, user['id'], upload['id'], data.title, 'file', data.language, data.display_mode, data.speakers, 1 if data.restore_audio else 0, 'queued', duration, time.time()))
        conn.execute('INSERT INTO usage_events(user_id,task_id,seconds,created_at) VALUES(?,?,?,?)', (user['id'], task_id, duration, time.time()))
    return {'id': task_id}


@app.get('/api/tasks')
def list_tasks(page: int = 1, page_size: int = 12, search: str = '', status: str = '', user=Depends(auth.current_user)):
    if page < 1 or not 1 <= page_size <= 50 or len(search) > 200:
        raise HTTPException(422, '分页或搜索条件无效。')
    where, params = 'user_id=?', [user['id']]
    if search:
        where += " AND title LIKE ? ESCAPE '\\'"
        params.append('%' + search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
    if status:
        if status == 'active':
            where += " AND status IN ('queued','submitting','processing','recording')"
        elif status == 'failed':
            where += " AND status IN ('failed','interrupted')"
        else:
            where += ' AND status=?'; params.append(status)
    count = db.one(f'SELECT COUNT(*) AS total FROM tasks WHERE {where}', params)['total']
    rows = db.all_rows(f'SELECT * FROM tasks WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?', (*params, page_size, (page - 1) * page_size))
    stats = db.one("SELECT COUNT(*) AS total,COALESCE(SUM(duration),0) AS seconds,SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS completed FROM tasks WHERE user_id=?", (user['id'],))
    return {'items': serialize_many(rows), 'total': count, 'stats': stats}


@app.get('/api/tasks/{task_id}')
def get_task(task_id: str, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if task['status'] == 'succeeded':
        insights.queue(task_id)
    return serialize(task, True)


@app.post('/api/tasks/{task_id}/insights', status_code=202)
def retry_insights(task_id: str, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if task['kind'] not in ('file', 'realtime') or task['status'] != 'succeeded':
        raise HTTPException(409, '请等待转写完成后生成概要。')
    insights.queue(task_id, force=True)
    result = insights.view(task_id)
    if result['status'] == 'unavailable':
        raise HTTPException(503, '概要服务尚未配置，请联系管理员。')
    return result


class EditSegment(BaseModel):
    id: int
    edited: str = Field(max_length=50000)
    speaker: str | None = Field(default=None, max_length=40)
    speaker_status: Literal['none', 'pending', 'identified', 'uncertain', 'failed'] | None = None


class EditTask(BaseModel):
    revision: int
    title: str = Field(min_length=1, max_length=200)
    segments: list[EditSegment] = Field(max_length=5000)


@app.patch('/api/tasks/{task_id}/segments')
def save_segments(task_id: str, data: EditTask, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if task['status'] not in ('succeeded', 'interrupted', 'failed'):
        raise HTTPException(409, '任务尚未完成，请稍后再校对。')
    source_changed = False
    with db.connect() as conn:
        if conn.execute('UPDATE tasks SET title=?,revision=revision+1 WHERE id=? AND revision=?', (data.title, task_id, data.revision)).rowcount != 1:
            raise HTTPException(409, '这份文字已在其他页面更新，请复制你的修改后刷新页面。')
        for segment in data.segments:
            row = conn.execute('SELECT * FROM segments WHERE id=? AND task_id=?', (segment.id, task_id)).fetchone()
            if not row:
                raise HTTPException(422, '校对内容包含无效段落。')
            if segment.speaker and task['speakers'] == 'none':
                raise HTTPException(422, '这份记录没有启用发言人标签。')
            speaker = row['speaker'] if task['speakers'] == 'auto' and segment.speaker_status == 'pending' else segment.speaker
            changed = (row['edited'] if row['edited'] is not None else row['original']) != segment.edited
            source_changed = source_changed or changed
            had_translation = task['display_mode'] != 'original' or row['translation_status'] != 'none'
            conn.execute('UPDATE segments SET edited=?,speaker=?,translation_status=?,translation_zh=?,translation_en=?,speaker_status=? WHERE id=?', (segment.edited, speaker, 'stale' if changed and had_translation else row['translation_status'], None if changed else row['translation_zh'], None if changed else row['translation_en'], 'identified' if speaker != row['speaker'] and speaker else row['speaker_status'], segment.id))
    if source_changed:
        insights.queue(task_id)
    return get_task(task_id, user)


class DisplayMode(BaseModel):
    display_mode: Literal['original', 'translation', 'bilingual']


@app.patch('/api/tasks/{task_id}/mode')
async def change_display_mode(task_id: str, data: DisplayMode, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if task['status'] not in ('recording', 'succeeded', 'interrupted'):
        raise HTTPException(409, '请等待音频识别完成后切换翻译。')
    check_mode(data.display_mode)
    with db.connect() as conn:
        conn.execute('UPDATE tasks SET display_mode=? WHERE id=?', (data.display_mode, task_id))
        if data.display_mode != 'original':
            conn.execute("UPDATE segments SET translation_status='pending',translation_error=NULL WHERE task_id=? AND translation_status IN ('none','stale')", (task_id,))
    if data.display_mode != 'original' and db.one("SELECT id FROM segments WHERE task_id=? AND translation_status='pending' LIMIT 1", (task_id,)):
        await broadcast_translations(task_id)
        job = queue_translation(task_id)
        app.state.translations.add(job)
        job.add_done_callback(app.state.translations.discard)
    return get_task(task_id, user)


@app.post('/api/tasks/{task_id}/translate', status_code=202)
async def retry_translation(task_id: str, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if not settings().translation_ready:
        raise HTTPException(503, '翻译服务尚未配置。')
    if task['status'] not in ('recording', 'succeeded', 'interrupted'):
        raise HTTPException(409, '请等待识别结束。')
    db.execute("UPDATE segments SET translation_status='pending',translation_error=NULL WHERE task_id=? AND translation_status IN ('none','failed','stale')", (task_id,))
    await broadcast_translations(task_id)
    job = queue_translation(task_id)
    app.state.translations.add(job)
    job.add_done_callback(app.state.translations.discard)
    return {'status': 'pending'}


@app.get('/api/tasks/{task_id}/audio-url')
def get_audio_url(task_id: str, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if not task['upload_id'] or task['status'] == 'deleting':
        raise HTTPException(404, '这份记录没有可播放的音频。')
    upload = db.one('SELECT * FROM uploads WHERE id=?', (task['upload_id'],))
    object_key = task.get('restored_object_key') or upload['object_key']
    try:
        return {'url': storage.audio_url(object_key), 'expires_in': settings().audio_url_seconds}
    except Exception:
        raise HTTPException(502, '暂时无法获取播放地址，请检查存储配置。')


def timestamp(ms):
    ms = int(ms)
    return f'{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}'


@app.get('/api/tasks/{task_id}/export')
def export(task_id: str, format: Literal['txt', 'srt'] = 'txt', mode: Literal['original', 'translation', 'bilingual'] = 'original', user=Depends(auth.current_user)):
    task = owned(task_id, user)
    segments = db.all_rows('SELECT * FROM segments WHERE task_id=? ORDER BY position', (task_id,))
    if not segments:
        raise HTTPException(409, '还没有可导出的文字。')
    if format == 'srt' and not all(s['start_ms'] is not None and s['end_ms'] is not None for s in segments):
        raise HTTPException(422, '识别结果没有完整时间戳，暂不能导出 SRT。')
    if mode != 'original' and any(s['translation_status'] != 'succeeded' for s in segments):
        raise HTTPException(409, '译文尚未全部生成或需要更新，请完成翻译后导出。')
    blocks = []
    for i, s in enumerate(segments, 1):
        text = s['edited'] if s['edited'] is not None else s['original']
        if mode == 'translation':
            text = (s['translation_en'] if providers.dominant_language(text) == 'zh' else s['translation_zh']) or ''
        elif mode == 'bilingual':
            text = (s['translation_zh'] or '') + '\n' + (s['translation_en'] or '')
        if s['speaker']:
            text = s['speaker'] + '：' + text
        blocks.append(f"{i}\n{timestamp(s['start_ms'])} --> {timestamp(s['end_ms'])}\n{text}" if format == 'srt' else text)
    filename = re.sub(r'[\x00-\x1f/\\:*?"<>|]', '_', task['title'])[:100] + '.' + format
    content = ('\ufeff' + '\n\n'.join(blocks) + '\n').encode('utf-8')
    return Response(content, media_type='application/x-subrip' if format == 'srt' else 'text/plain; charset=utf-8', headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(filename)}"})


@app.post('/api/tasks/{task_id}/retry', status_code=202)
def retry(task_id: str, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if task['kind'] != 'file' or task['status'] != 'failed':
        raise HTTPException(409, '只有失败的文件任务可以重新转写。')
    if not settings().upload_ready:
        raise HTTPException(503, '识别服务尚未配置。')
    with db.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        quota(conn, user['id'], task['duration'])
        if conn.execute("UPDATE tasks SET status='queued',provider_id=NULL,error=NULL,poll_failures=0,next_poll=0,started_at=NULL,finished_at=NULL WHERE id=? AND status='failed'", (task_id,)).rowcount != 1:
            raise HTTPException(409, '任务状态已改变，请刷新。')
        conn.execute('DELETE FROM segments WHERE task_id=?', (task_id,))
        conn.execute('INSERT INTO usage_events(user_id,task_id,seconds,created_at) VALUES(?,?,?,?)', (user['id'], task_id, task['duration'], time.time()))
    return {'id': task_id}


@app.delete('/api/tasks/{task_id}', status_code=202)
def delete(task_id: str, user=Depends(auth.current_user)):
    task = owned(task_id, user)
    if task['status'] in ('submitting', 'processing', 'recording') or task_id in translation_locks:
        raise HTTPException(409, '任务正在处理，请结束或等待完成后删除。')
    if not db.execute("UPDATE tasks SET status='deleting',next_poll=0 WHERE id=? AND status NOT IN ('submitting','processing','recording')", (task_id,)):
        raise HTTPException(409, '任务已开始处理，请等待完成后删除。')
    return {'status': 'deleting'}


class RealtimeSettings(TaskSettings):
    speakers: Literal['auto', 'one', 'manual'] = 'auto'


@app.post('/api/realtime/sessions', status_code=201)
def create_realtime(data: RealtimeSettings, user=Depends(auth.current_user)):
    if not settings().realtime_ready:
        raise HTTPException(503, '实时语音服务尚未配置。')
    if data.speakers == 'auto' and not settings().realtime_diarization_ready:
        raise HTTPException(503, '自动发言人识别模型尚未就绪，请先准备本地声纹模型，或选择手动区分、单人记录。')
    check_mode(data.display_mode)
    task_id = uuid.uuid4().hex
    reserve = settings().realtime_max_minutes * 60
    with db.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        quota(conn, user['id'], reserve)
        conn.execute('INSERT INTO tasks(id,user_id,title,kind,language,display_mode,speakers,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)', (task_id, user['id'], datetime.now(timezone(timedelta(hours=8))).strftime('实时记录 · %m月%d日 %H:%M'), 'realtime', data.language, data.display_mode, data.speakers, 'recording', time.time()))
        conn.execute('INSERT INTO usage_events(user_id,task_id,seconds,created_at) VALUES(?,?,?,?)', (user['id'], task_id, reserve, time.time()))
    return {'id': task_id}


@app.websocket('/api/realtime/sessions/{task_id}/stream')
async def realtime(socket: WebSocket, task_id: str):
    await stream_session(socket, task_id)
