import asyncio
import base64
import contextlib
import json
import time
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import websockets
from fastapi import WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosed, InvalidStatus
from . import db, providers, insights
from .auth import COOKIE, find_user
from .config import settings
from .worker import translate_task
from .speaker_recognition import OnlineSpeakerRecognizer

active_sessions = set()
session_senders = {}
background_translations = {}
background_speakers = set()


class PcmWindow:
    """A bounded in-memory audio window indexed by provider audio milliseconds."""
    def __init__(self, max_seconds=40):
        self.capacity = max_seconds * 32000
        self.data = bytearray()
        self.total = 0

    def append(self, pcm):
        self.data.extend(pcm)
        self.total += len(pcm)
        if len(self.data) > self.capacity:
            del self.data[:len(self.data) - self.capacity]

    def utterance(self, start_ms, end_ms):
        base = self.total - len(self.data)
        start = max(base, min(self.total, int(start_ms * 16) * 2))
        end = max(start, min(self.total, int(end_ms * 16) * 2))
        return bytes(self.data[start - base:end - base])


def queue_speaker(task_id, segment_id, pcm, recognizer):
    async def run():
        try:
            match = await recognizer.classify(pcm)
            status = 'identified' if match.label else 'failed' if match.reason in ('error', 'unavailable', 'invalid_embedding', 'invalid_audio') else 'uncertain'
            notes = {
                'too_short': '这句话较短，暂未区分发言人。',
                'silence': '有效语音不足，暂未区分发言人。',
                'noisy': '声音不够清晰，暂未区分发言人。',
                'ambiguous': '声音特征较接近，暂未区分发言人。',
                'speaker_limit': '已达到本次自动识别的发言人数上限。',
            }
            note = None if match.label else notes.get(match.reason, '发言人识别未完成，转写文字已保留。')
            updated = db.execute("UPDATE segments SET speaker=?,speaker_status=?,speaker_confidence=?,speaker_note=? WHERE id=? AND task_id=? AND speaker_status='pending'", (match.label, status, match.confidence, note, segment_id, task_id))
            sender = session_senders.get(task_id)
            if updated and sender:
                row = db.one('SELECT * FROM segments WHERE id=?', (segment_id,))
                with contextlib.suppress(Exception):
                    await sender({'type': 'speaker_update', 'segment': row})
        except asyncio.CancelledError:
            db.execute("UPDATE segments SET speaker_status='failed',speaker_note='服务重启，发言人识别未完成；转写文字已保留。' WHERE id=? AND speaker_status='pending'", (segment_id,))
            raise
        except Exception:
            db.execute("UPDATE segments SET speaker_status='failed',speaker_note='发言人识别未完成，转写文字已保留。' WHERE id=? AND speaker_status='pending'", (segment_id,))

    job = asyncio.create_task(run())
    background_speakers.add(job)
    job.add_done_callback(background_speakers.discard)
    return job


async def broadcast_segment_translation(task_id, segment_id):
    sender = session_senders.get(task_id)
    if sender:
        segment = db.one('SELECT * FROM segments WHERE id=? AND task_id=?', (segment_id, task_id))
        if segment:
            with contextlib.suppress(Exception):
                await sender({'type': 'translation', 'segment': segment})


async def broadcast_translations(task_id):
    sender = session_senders.get(task_id)
    if sender:
        for segment in db.all_rows('SELECT * FROM segments WHERE task_id=? ORDER BY position', (task_id,)):
            with contextlib.suppress(Exception):
                await sender({'type': 'translation', 'segment': segment})


def queue_translation(task_id):
    """Translate confirmed text independently of the microphone lifecycle."""
    existing = background_translations.get(task_id)
    if existing and not existing.done():
        return existing

    async def notify(segment_id):
        await broadcast_segment_translation(task_id, segment_id)

    async def run():
        try:
            while True:
                await translate_task(task_id, on_segment=notify)
                if not db.one("SELECT id FROM segments WHERE task_id=? AND translation_status IN ('pending','stale') LIMIT 1", (task_id,)):
                    break
        finally:
            if background_translations.get(task_id) is asyncio.current_task():
                background_translations.pop(task_id, None)

    job = asyncio.create_task(run())
    background_translations[task_id] = job
    return job


def clean_speaker(value):
    if not isinstance(value, str):
        return None
    name = value.strip()
    return name if 0 < len(name) <= 40 and not any(ord(char) < 32 for char in name) else None


def speaker_identifier(event):
    """Accept a real provider identity when present, never infer it from words."""
    value = event.get('speaker_id')
    if value is None and isinstance(event.get('speaker'), dict):
        value = event['speaker'].get('id')
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value) if value >= 0 else None
    if isinstance(value, str) and value.strip() and value.strip() != '-1':
        return value.strip()[:100]
    return None


def realtime_error(error: Exception) -> str:
    if isinstance(error, InvalidStatus):
        status = error.response.status_code
        return {401: '实时服务鉴权失败，请检查实时 API Key 与地域。',
                403: '实时服务拒绝访问，请检查实时模型权限与地域。',
                429: '实时服务额度不足或连接过多，请稍后重试。'}.get(
                    status, f'实时服务连接失败（{status}），请检查实时模型与接口地址。')
    if isinstance(error, TimeoutError):
        return '实时会话超时，已确认的文字已保留。'
    if isinstance(error, (ConnectionClosed, OSError)):
        return '云端实时连接中断，已确认的文字已保留，请检查网络后重新开始。'
    return providers.public_error(error)


def provider_url(base_url: str, model: str) -> str:
    """Add the model without corrupting an existing provider query string."""
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query['model'] = model
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def transcript_event(event: dict) -> tuple[str, str] | None:
    """Normalize the transcript event names used by Qwen and OpenAI-compatible gateways.

    The configured DashScope protocol uses the conversation.item events. Some
    compatible gateways expose the same data as response audio transcript
    events, so accepting both keeps the browser-facing protocol stable.
    """
    kind = event.get('type', '')
    if kind in ('conversation.item.input_audio_transcription.text', 'response.audio_transcript.delta', 'response.output_text.delta'):
        text = event.get('text') or event.get('delta') or ''
        return 'partial', text
    if kind in ('conversation.item.input_audio_transcription.completed', 'response.audio_transcript.done', 'response.output_text.done'):
        text = event.get('transcript') or event.get('text') or event.get('delta') or ''
        return 'completed', text
    return None


async def stream_session(socket: WebSocket, task_id: str):
    config = settings()
    user = find_user(socket.cookies.get(COOKIE))
    origin = socket.headers.get('origin', '')
    allowed = config.allowed_origins
    task = db.one('SELECT * FROM tasks WHERE id=? AND user_id=?', (task_id, user['id'])) if user else None
    if not task or origin not in allowed or task['status'] != 'recording' or task['started_at'] or not config.realtime_ready:
        await socket.close(code=1008)
        return
    if len(active_sessions) >= config.realtime_max_connections or task_id in active_sessions:
        await socket.close(code=1013)
        return
    active_sessions.add(task_id)
    send_lock = asyncio.Lock()
    finishing = asyncio.Event()
    provider_done = asyncio.Event()
    completed = False
    position = 0
    audio_bytes = 0
    automatic = task['speakers'] == 'auto'
    current_speaker = None if automatic else '发言人 1'
    item_speakers = {}
    provider_speakers = {}
    speaker_boundaries = [(0, current_speaker)]
    audio_window = PcmWindow()
    utterances = {}
    last_auto_end_ms = 0
    recognizer = OnlineSpeakerRecognizer(config.speaker_model_path) if automatic else None

    async def send(data):
        async with send_lock:
            await socket.send_json(data)

    def event_speaker(event, item_id):
        identity = speaker_identifier(event)
        if identity is not None and task['speakers'] != 'one':
            return provider_speakers.setdefault(identity, f'发言人 {len(provider_speakers) + 1}')
        if automatic:
            return None
        if item_id in item_speakers:
            return item_speakers[item_id]
        start_ms = event.get('audio_start_ms')
        if isinstance(start_ms, (int, float)) and not isinstance(start_ms, bool) and start_ms >= 0:
            start_byte = start_ms * 32
            return next((name for boundary, name in reversed(speaker_boundaries) if boundary <= start_byte), current_speaker)
        return current_speaker

    try:
        await socket.accept()
        session_senders[task_id] = send
        if recognizer and not await recognizer.prepare():
            raise ValueError('自动发言人识别模型未能加载，请检查本地声纹模型后重试。')
        db.execute('UPDATE tasks SET started_at=? WHERE id=?', (time.time(), task_id))
        async with websockets.connect(provider_url(config.realtime_url, config.realtime_model), additional_headers={'Authorization': f'Bearer {config.realtime_api_key}', 'OpenAI-Beta': 'realtime=v1'}, proxy=True if config.cloud_trust_env else None, open_timeout=15, max_size=2 ** 20, ping_interval=20) as upstream:
            await upstream.send(json.dumps({'event_id': uuid.uuid4().hex, 'type': 'session.update', 'session': {'modalities': ['text'], 'input_audio_format': 'pcm', 'sample_rate': 16000, 'input_audio_transcription': {**({'language': task['language']} if task['language'] != 'mixed' else {})}, 'turn_detection': {'type': 'server_vad', 'threshold': .2, 'silence_duration_ms': 800}}}))
            # Qwen/DashScope realtime protocol: readiness follows session.updated.
            async with asyncio.timeout(15):
                while True:
                    event = json.loads(await upstream.recv())
                    if event.get('type') == 'error':
                        raise ValueError('实时服务拒绝会话设置，请核对模型与实时协议。')
                    # session.created precedes applying our audio settings.
                    # Capture must wait for session.updated, including any
                    # configuration rejection following session.created.
                    if event.get('type') == 'session.updated':
                        break
            await send({'type': 'ready', 'speaker': current_speaker, 'speakers': task['speakers'], **({'diarization': True} if automatic else {})})

            async def receive_audio():
                nonlocal audio_bytes, current_speaker
                while True:
                    message = await socket.receive()
                    if message['type'] == 'websocket.disconnect':
                        raise WebSocketDisconnect()
                    if message.get('bytes'):
                        audio = message['bytes']
                        if len(audio) > 64000 or len(audio) % 2:
                            raise ValueError('音频分片格式不正确。')
                        limit = config.realtime_max_minutes * 60 * 32000
                        audio = audio[:limit - audio_bytes]
                        audio_bytes += len(audio)
                        if automatic:
                            audio_window.append(audio)
                        await upstream.send(json.dumps({'event_id': uuid.uuid4().hex, 'type': 'input_audio_buffer.append', 'audio': base64.b64encode(audio).decode()}))
                        if audio_bytes >= limit:
                            finishing.set()
                            await send({'type': 'finishing', 'reason': 'duration_limit'})
                            await upstream.send(json.dumps({'event_id': uuid.uuid4().hex, 'type': 'session.finish'}))
                            return
                    elif message.get('text'):
                        data = json.loads(message['text'])
                        if data.get('type') == 'finish':
                            finishing.set()
                            # session.finish flushes trailing audio and produces session.finished.
                            await upstream.send(json.dumps({'event_id': uuid.uuid4().hex, 'type': 'session.finish'}))
                            return
                        if data.get('type') == 'speaker':
                            name = clean_speaker(data.get('speaker'))
                            if task['speakers'] != 'manual' or not name:
                                await send({'type': 'control_error', 'command': 'speaker', 'message': '请在手动区分模式中使用 1–40 个字符的发言人名称。'})
                                continue
                            current_speaker = name
                            speaker_boundaries.append((audio_bytes, name))
                            # Keep the active label available for task recovery/inspection.
                            db.execute('UPDATE tasks SET provider_settings=? WHERE id=?', (json.dumps({'active_speaker': name}, ensure_ascii=False), task_id))
                            await send({'type': 'speaker', 'speaker': name})

            async def receive_transcripts():
                nonlocal position, last_auto_end_ms
                partials = {}
                confirmed_items = set()
                async for raw in upstream:
                    event = json.loads(raw)
                    kind = event.get('type')
                    item_id = event.get('item_id') or event.get('response_id')
                    partial_key = item_id or 'current'
                    transcript = transcript_event(event)
                    if kind == 'input_audio_buffer.speech_started' and item_id:
                        item_speakers[item_id] = event_speaker(event, item_id)
                        if automatic:
                            start_ms = event.get('audio_start_ms')
                            if isinstance(start_ms, (int, float)) and not isinstance(start_ms, bool) and start_ms >= 0:
                                utterances.setdefault(item_id, {})['start_ms'] = start_ms
                    elif kind == 'input_audio_buffer.speech_stopped' and item_id and automatic:
                        end_ms = event.get('audio_end_ms')
                        if isinstance(end_ms, (int, float)) and not isinstance(end_ms, bool) and end_ms >= 0:
                            utterances.setdefault(item_id, {})['end_ms'] = end_ms
                    if transcript and transcript[0] == 'partial':
                        label = event_speaker(event, partial_key)
                        item_speakers.setdefault(partial_key, label)
                        # Delta events contain only the newly recognized
                        # characters; conversation events contain the full
                        # current hypothesis. Normalize both to one partial
                        # string for the browser.
                        partial_text = partials.get(partial_key, '') + transcript[1] if kind.endswith('.delta') else transcript[1] + event.get('stash', '')
                        partials[partial_key] = partial_text
                        await send({'type': 'partial', 'text': partial_text, 'speaker': label, **({'speaker_status': 'pending'} if automatic else {})})
                    elif transcript and transcript[0] == 'completed':
                        text = transcript[1].strip()
                        partials.pop(partial_key, None)
                        if item_id in confirmed_items:
                            continue
                        if not text:
                            await send({'type': 'partial', 'text': ''})
                            continue
                        if item_id:
                            confirmed_items.add(item_id)
                        label = event_speaker(event, partial_key)
                        item_speakers.pop(partial_key, None)
                        voice_status = 'pending' if automatic and label is None else 'identified'
                        pcm = b''
                        if automatic and label is None:
                            timing = utterances.pop(partial_key, {})
                            start_ms = timing.get('start_ms', last_auto_end_ms)
                            end_ms = timing.get('end_ms', audio_window.total / 32)
                            pcm = audio_window.utterance(start_ms, end_ms)
                            last_auto_end_ms = max(last_auto_end_ms, end_ms)
                        current_mode = db.one('SELECT display_mode FROM tasks WHERE id=?', (task_id,))['display_mode']
                        with db.connect() as conn:
                            row = conn.execute('INSERT INTO segments(task_id,position,speaker,speaker_status,original,language,translation_status) VALUES(?,?,?,?,?,?,?)', (task_id, position, label, voice_status, text, providers.language_of(text), 'pending' if current_mode != 'original' else 'none'))
                            segment_id = row.lastrowid
                        position += 1
                        segment = db.one('SELECT * FROM segments WHERE id=?', (segment_id,))
                        await send({'type': 'segment', 'segment': segment})
                        if voice_status == 'pending':
                            queue_speaker(task_id, segment_id, pcm, recognizer)
                        if current_mode != 'original':
                            queue_translation(task_id)
                    elif kind == 'session.finished':
                        provider_done.set()
                        return
                    elif kind in ('error', 'conversation.item.input_audio_transcription.failed'):
                        raise ValueError('实时识别服务返回错误，已确认文字已保留，请检查配额和接口配置。')
                raise ValueError('云端实时连接中断，已确认的文字已保留。')

            input_job = asyncio.create_task(receive_audio())
            output_job = asyncio.create_task(receive_transcripts())
            try:
                async with asyncio.timeout(config.realtime_max_minutes * 60 + 30):
                    done, pending = await asyncio.wait({input_job, output_job}, return_when=asyncio.FIRST_COMPLETED)
                    for job in done:
                        job.result()
                    if not finishing.is_set():
                        raise ValueError('实时连接意外结束。')
                    async with asyncio.timeout(30):
                        await output_job
                        await provider_done.wait()
                    completed = True
                completed = True
            finally:
                for job in (input_job, output_job):
                    job.cancel()
                await asyncio.gather(input_job, output_job, return_exceptions=True)
    except (WebSocketDisconnect, asyncio.CancelledError):
        db.execute('UPDATE tasks SET error=? WHERE id=?', ('实时连接已中断，已确认的文字已保留，请重新开始录音。', task_id))
    except Exception as exc:
        message = realtime_error(exc)
        db.execute('UPDATE tasks SET error=? WHERE id=?', (message, task_id))
        with contextlib.suppress(Exception):
            await send({'type': 'error', 'message': message})
    finally:
        # Slow translations continue after ASR completes. The result page polls
        # pending rows; ending a recording must not wait for the text model.
        session_senders.pop(task_id, None)
        duration = min(config.realtime_max_minutes * 60, audio_bytes / 32000)
        with db.connect() as conn:
            conn.execute('UPDATE tasks SET status=?,duration=?,finished_at=? WHERE id=?', ('succeeded' if completed else 'interrupted', duration, time.time(), task_id))
            conn.execute('UPDATE usage_events SET seconds=? WHERE task_id=?', (duration, task_id))
        if completed:
            # Queue only after the final transcript and measured duration are
            # committed. The worker generates the overview independently.
            with contextlib.suppress(Exception):
                insights.queue(task_id)
        with contextlib.suppress(Exception):
            task = db.one('SELECT status,error FROM tasks WHERE id=?', (task_id,))
            await send({'type': 'done', **task})
            await socket.close()
        active_sessions.discard(task_id)
