import asyncio
import contextlib
import json
import logging
import time
from . import audio_restore, db, providers, storage, insights
from .config import settings

logger = logging.getLogger('tingxu.worker')
translation_locks = set()
translation_completions = {}


async def translate_task(task_id, on_segment=None):
    if task_id in translation_locks:
        completion = translation_completions.get(task_id)
        if completion:
            await asyncio.shield(completion)
        return
    translation_locks.add(task_id)
    completion = asyncio.get_running_loop().create_future()
    translation_completions[task_id] = completion
    cache = {}
    try:
        while True:
            # Failed rows require an explicit retry. A new utterance must not
            # repeatedly bill a broken translation while the user is speaking.
            pending = db.all_rows("SELECT * FROM segments WHERE task_id=? AND translation_status IN ('pending','stale') ORDER BY position", (task_id,))
            if not pending:
                break
            for segment in pending:
                text = segment['edited'] if segment['edited'] is not None else segment['original']
                try:
                    if text not in cache:
                        cache[text] = await providers.translate(text, providers.language_of(text))
                    translated = cache[text]
                    updated = db.execute("UPDATE segments SET translation_zh=?,translation_en=?,translation_status='succeeded',translation_error=NULL WHERE id=? AND COALESCE(edited,original)=?", (translated['zh'], translated['en'], segment['id'], text))
                except Exception as exc:
                    updated = db.execute("UPDATE segments SET translation_status='failed',translation_error=? WHERE id=? AND COALESCE(edited,original)=?", (providers.public_error(exc), segment['id'], text))
                if updated and on_segment is not None:
                    await on_segment(segment['id'])
    except asyncio.CancelledError:
        completion.cancel()
        raise
    finally:
        translation_locks.discard(task_id)
        translation_completions.pop(task_id, None)
        if not completion.done():
            completion.set_result(None)


async def complete(task, segments):
    if task.get('restore_audio'):
        segments = await providers.correct_restored_segments(segments)
    with db.connect() as conn:
        row = conn.execute('SELECT status FROM tasks WHERE id=?', (task['id'],)).fetchone()
        if not row or row['status'] == 'deleting':
            return
        for segment in segments:
            conn.execute('INSERT INTO segments(task_id,position,start_ms,end_ms,speaker,original,language,translation_status) VALUES(?,?,?,?,?,?,?,?)', (task['id'], segment['position'], segment['start_ms'], segment['end_ms'], segment['speaker'], segment['original'], segment['language'], 'pending' if task['display_mode'] != 'original' else 'none'))
        conn.execute("UPDATE tasks SET status='succeeded',finished_at=?,error=NULL WHERE id=?", (time.time(), task['id']))
    insights.queue(task['id'])
    if task['display_mode'] != 'original':
        await translate_task(task['id'])


async def process(task):
    try:
        if task['status'] == 'queued':
            claimed = db.execute("UPDATE tasks SET status='submitting',started_at=?,provider_settings=? WHERE id=? AND status='queued'", (time.time(), json.dumps({'protocol': settings().asr_protocol, 'model': providers.audio_model(task['speakers']), 'language': task['language'], 'speakers': task['speakers']}), task['id']))
            if not claimed:
                return
            upload = db.one('SELECT object_key,filename FROM uploads WHERE id=?', (task['upload_id'],))
            source_key = upload['object_key']
            task['audio_format'] = upload['filename'].rsplit('.', 1)[-1].lower()
            if task.get('restore_audio'):
                restored_key = f"users/{task['user_id']}/{task['id']}_restored.wav"
                engine = await asyncio.to_thread(audio_restore.restore_oss_object, source_key, restored_key)
                db.execute('UPDATE tasks SET restored_object_key=? WHERE id=?', (restored_key, task['id']))
                source_key = restored_key
                task['audio_format'] = 'wav'
                logger.info('Restored audio for task %s using %s', task['id'], engine)
            url = await asyncio.to_thread(storage.audio_url, source_key, True)
            provider_id, segments = await providers.submit_audio(url, task)
            if provider_id:
                db.execute("UPDATE tasks SET provider_id=?,status='processing',next_poll=? WHERE id=? AND status='submitting'", (provider_id, time.time() + 5, task['id']))
            else:
                await complete(task, segments)
        elif task['status'] == 'processing':
            if time.time() - task['started_at'] > settings().task_timeout_seconds:
                db.fail(task['id'], '云端任务超过等待时限，请先在供应商控制台核对处理结果，再决定是否重新计费转写。')
                return
            try:
                segments = await providers.poll_audio(task['provider_id'], task['speakers'])
                if segments is not None:
                    await complete(task, segments)
                else:
                    db.execute('UPDATE tasks SET next_poll=?,poll_failures=0 WHERE id=?', (time.time() + 8, task['id']))
            except ValueError:
                raise
            except Exception as exc:
                failures = task['poll_failures'] + 1
                if failures >= 8:
                    raise
                db.execute('UPDATE tasks SET poll_failures=?,next_poll=? WHERE id=?', (failures, time.time() + min(120, 5 * 2 ** failures), task['id']))
                logger.warning('Provider polling delayed for task %s (%s)', task['id'], type(exc).__name__)
    except Exception as exc:
        logger.error('Task %s failed (%s)', task['id'], type(exc).__name__)
        db.fail(task['id'], providers.public_error(exc))


async def cleanup():
    now = time.time()
    db.execute('DELETE FROM sessions WHERE expires_at<?', (now,))
    db.execute('DELETE FROM auth_attempts WHERE reset_at<?', (now,))
    # Release unused reserved minutes; keep the daily task-count event to limit abuse.
    with db.connect() as conn:
        conn.execute("UPDATE usage_events SET seconds=0 WHERE task_id IN (SELECT id FROM tasks WHERE status='recording' AND started_at IS NULL AND created_at<?)", (now - 120,))
        conn.execute("UPDATE tasks SET status='interrupted',error='录音会话未连接或已超时。',finished_at=? WHERE status='recording' AND started_at IS NULL AND created_at<?", (now, now - 120))
    for task in db.all_rows("SELECT * FROM tasks WHERE status='deleting' AND next_poll<? LIMIT 10", (now,)):
        try:
            upload = db.one('SELECT * FROM uploads WHERE id=?', (task['upload_id'],)) if task['upload_id'] else None
            if upload:
                await asyncio.to_thread(storage.bucket().delete_object, upload['object_key'])
            if task.get('restored_object_key'):
                await asyncio.to_thread(storage.bucket().delete_object, task['restored_object_key'])
            with db.connect() as conn:
                conn.execute('DELETE FROM tasks WHERE id=?', (task['id'],))
                if upload:
                    conn.execute('DELETE FROM uploads WHERE id=?', (upload['id'],))
        except Exception as exc:
            db.execute('UPDATE tasks SET next_poll=?,error=? WHERE id=?', (now + 300, '文件清理暂未完成，系统将自动重试。', task['id']))
            logger.warning('Object cleanup delayed (%s)', type(exc).__name__)
    for upload in db.all_rows('SELECT * FROM uploads WHERE confirmed=0 AND created_at<? LIMIT 10', (now - 86400,)):
        try:
            await asyncio.to_thread(storage.bucket().delete_object, upload['object_key'])
            db.execute('DELETE FROM uploads WHERE id=? AND confirmed=0', (upload['id'],))
        except Exception:
            logger.warning('Orphan upload cleanup delayed')


async def run_worker():
    db.execute("UPDATE segments SET speaker_status='failed',speaker_note='服务重启，发言人识别未完成；转写文字已保留。' WHERE speaker_status='pending'")
    db.execute("UPDATE task_insights SET status='pending' WHERE status='processing'")
    # A submitting task might already be billed. Never resubmit it automatically after a restart.
    db.execute("UPDATE tasks SET status='failed',error='服务在提交期间重启，云端是否受理暂不确定。请核对供应商控制台，避免重复计费。',finished_at=? WHERE status='submitting'", (time.time(),))
    with db.connect() as conn:
        conn.execute("UPDATE usage_events SET seconds=0 WHERE task_id IN (SELECT id FROM tasks WHERE status='recording' AND started_at IS NULL)")
        conn.execute("UPDATE tasks SET status='interrupted',error='服务重启，已确认的文字已保留。',finished_at=? WHERE status='recording'", (time.time(),))
    active = {}
    last_cleanup = 0
    try:
        while True:
            for task_id, job in list(active.items()):
                if job.done():
                    with contextlib.suppress(Exception):
                        job.result()
                    del active[task_id]
            available = settings().task_concurrency - len(active)
            if available > 0:
                for task in db.all_rows("SELECT * FROM tasks WHERE status IN ('queued','processing') AND next_poll<=? ORDER BY created_at LIMIT 20", (time.time(),)):
                    if task['id'] not in active:
                        active[task['id']] = asyncio.create_task(process(task))
                        available -= 1
                    if available <= 0:
                        break
            # Complete translations interrupted by process termination.
            if available > 0:
                candidate = db.one("SELECT DISTINCT s.task_id FROM segments s JOIN tasks t ON s.task_id=t.id WHERE s.translation_status='pending' AND t.status IN ('succeeded','interrupted') LIMIT 1")
                if candidate and candidate['task_id'] not in active:
                    active[candidate['task_id']] = asyncio.create_task(translate_task(candidate['task_id']))
                    available -= 1
            if available > 0:
                for candidate in db.all_rows("SELECT i.task_id FROM task_insights i JOIN tasks t ON t.id=i.task_id WHERE i.status='pending' AND t.status='succeeded' ORDER BY i.updated_at LIMIT 10"):
                    if candidate['task_id'] not in active:
                        active[candidate['task_id']] = asyncio.create_task(insights.generate(candidate['task_id']))
                        break
            if time.time() - last_cleanup > 30:
                await cleanup()
                last_cleanup = time.time()
            await asyncio.sleep(2)
    finally:
        for job in active.values():
            job.cancel()
        await asyncio.gather(*active.values(), return_exceptions=True)
