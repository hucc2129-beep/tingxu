import asyncio
import json
import time
import uuid
import pytest
from fastapi.testclient import TestClient
from app import db, main, providers, worker
from app.config import settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Always isolate tests from real local credentials, including .env values.
    for key in ('ASR_API_KEY', 'REALTIME_API_KEY', 'TRANSLATION_API_KEY', 'INSIGHTS_API_KEY', 'OSS_ACCESS_KEY_ID', 'OSS_ACCESS_KEY_SECRET', 'OSS_ROLE_NAME'):
        monkeypatch.setenv(key, '')
    monkeypatch.setenv('ASR_PROTOCOL', 'openai_audio_chat')
    monkeypatch.setenv('ASR_DIARIZATION_MODEL', '')
    monkeypatch.setenv('MAX_DURATION_MINUTES', '60')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'test.db'))
    monkeypatch.setenv('APP_ENV', 'development')
    monkeypatch.setenv('COOKIE_SECURE', 'false')
    settings.cache_clear()

    async def idle():
        await asyncio.Event().wait()
    monkeypatch.setattr(main, 'run_worker', idle)
    with TestClient(main.app, headers={'origin': 'http://testserver'}) as value:
        yield value
    settings.cache_clear()


def register(client, name='student'):
    response = client.post('/api/auth/register', json={'username': name, 'password': 'correct-horse-88'})
    assert response.status_code == 201, response.text
    return response.json()


def seed_task(user, status='succeeded', mode='original', timestamps=True):
    task_id = uuid.uuid4().hex
    db.execute('INSERT INTO tasks(id,user_id,title,kind,language,display_mode,status,duration,created_at) VALUES(?,?,?,?,?,?,?,?,?)', (task_id, user['id'], '课堂记录', 'file', 'zh', mode, status, 30, time.time()))
    db.execute('INSERT INTO segments(task_id,position,start_ms,end_ms,original,language) VALUES(?,?,?,?,?,?)', (task_id, 0, 0 if timestamps else None, 1500 if timestamps else None, '原始识别结果', 'zh'))
    return task_id, db.one('SELECT id FROM segments WHERE task_id=?', (task_id,))['id']


def test_auth_cookie_password_and_logout(client):
    user = register(client)
    row = db.one('SELECT * FROM users WHERE id=?', (user['id'],))
    assert row['password_hash'].startswith('scrypt$')
    assert 'correct-horse' not in row['password_hash']
    assert client.get('/api/auth/me').json()['id'] == user['id']
    assert client.post('/api/auth/logout').status_code == 204
    assert client.get('/api/auth/me').status_code == 401
    response = client.post('/api/auth/login', json={'username': 'student', 'password': 'correct-horse-88'})
    assert response.status_code == 200
    assert 'HttpOnly' in response.headers['set-cookie']
    assert client.post('/api/auth/login', json={'username': 'student', 'password': 'wrong-password'}).status_code == 401


def test_cross_origin_writes_rejected(client):
    assert client.post('/api/auth/register', headers={'origin': 'https://evil.example'}, json={'username': 'hacker', 'password': 'password88'}).status_code == 403
    assert db.one('SELECT COUNT(*) n FROM users')['n'] == 0


def test_user_isolation_all_task_routes(client):
    owner = register(client)
    task_id, segment_id = seed_task(owner)
    client.post('/api/auth/logout')
    register(client, 'other_student')
    assert client.get('/api/tasks').json()['total'] == 0
    for path in ('', '/audio-url', '/export'):
        assert client.get(f'/api/tasks/{task_id}{path}').status_code == 404
    for path in ('/retry', '/translate'):
        assert client.post(f'/api/tasks/{task_id}{path}').status_code == 404
    assert client.delete(f'/api/tasks/{task_id}').status_code == 404
    assert client.patch(f'/api/tasks/{task_id}/segments', json={'revision': 0, 'title': 'attempt', 'segments': [{'id': segment_id, 'edited': 'hacked'}]}).status_code == 404
    assert db.one('SELECT original FROM segments WHERE id=?', (segment_id,))['original'] == '原始识别结果'


def test_edit_retains_original_and_conflicts(client):
    user = register(client)
    task_id, segment_id = seed_task(user, mode='bilingual')
    payload = {'revision': 0, 'title': '校对记录', 'segments': [{'id': segment_id, 'edited': '修正文字'}]}
    response = client.patch(f'/api/tasks/{task_id}/segments', json=payload)
    assert response.status_code == 200, response.text
    segment = response.json()['segments'][0]
    assert segment['original'] == '原始识别结果'
    assert segment['edited'] == '修正文字'
    assert segment['translation_status'] == 'stale'
    assert client.patch(f'/api/tasks/{task_id}/segments', json=payload).status_code == 409
    exported = client.get(f'/api/tasks/{task_id}/export').text
    assert '修正文字' in exported
    assert client.get(f'/api/tasks/{task_id}/export?mode=bilingual').status_code == 409


def test_foreign_segment_edit_rolls_back(client):
    user = register(client)
    task_id, _ = seed_task(user)
    other_id, segment_id = seed_task(user)
    response = client.patch(f'/api/tasks/{task_id}/segments', json={'revision': 0, 'title': 'should-rollback', 'segments': [{'id': segment_id, 'edited': 'wrong task'}]})
    assert response.status_code == 422
    assert db.one('SELECT revision,title FROM tasks WHERE id=?', (task_id,)) == {'revision': 0, 'title': '课堂记录'}


def test_srt_requires_real_timestamps(client):
    user = register(client)
    task_id, _ = seed_task(user)
    response = client.get(f'/api/tasks/{task_id}/export?format=srt')
    assert response.status_code == 200
    assert '00:00:00,000 --> 00:00:01,500' in response.text
    missing, _ = seed_task(user, timestamps=False)
    assert client.get(f'/api/tasks/{missing}/export?format=srt').status_code == 422


def test_usage_survives_deleted_task(client):
    user = register(client)
    task_id, _ = seed_task(user)
    db.execute('INSERT INTO usage_events(user_id,task_id,seconds,created_at) VALUES(?,?,?,?)', (user['id'], task_id, settings().daily_audio_minutes * 60, time.time()))
    db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
    with db.connect() as conn, pytest.raises(main.HTTPException) as exc:
        main.quota(conn, user['id'], 1)
    assert exc.value.status_code == 429


def test_unconfigured_features_honest(client):
    config = settings()
    config.asr_api_key = ''; config.realtime_api_key = ''; config.translation_api_key = ''
    register(client)
    caps = client.get('/api/capabilities').json()
    assert not caps['upload'] and not caps['realtime'] and not caps['diarization']
    assert client.post('/api/realtime/sessions', json={}).status_code == 503
    assert client.post('/api/uploads/presign', json={'filename': 'test.mp3', 'size': 100}).status_code == 503


def test_upload_validation_and_duplicate_submit(client, monkeypatch):
    user = register(client)
    config = settings()
    config.asr_api_key = config.asr_base_url = config.asr_model = 'configured'
    config.oss_access_key_id = config.oss_access_key_secret = 'configured'
    monkeypatch.setattr(main.storage, 'upload_ticket', lambda key, extension: ('https://example.test/upload', {'Content-Type': 'audio/mpeg'}))
    monkeypatch.setattr(main.storage, 'validate_audio', lambda *args: 30)
    assert client.post('/api/uploads/presign', json={'filename': 'test.exe', 'size': 100}).status_code == 422
    ticket = client.post('/api/uploads/presign', json={'filename': 'test.mp3', 'size': 100}).json()
    payload = {'upload_id': ticket['id'], 'title': '真实任务', 'speakers': 'one'}
    response = client.post('/api/tasks', json=payload)
    assert response.status_code == 201, response.text
    assert client.post('/api/tasks', json=payload).status_code == 404
    assert client.get('/api/tasks').json()['total'] == 1
    # No client URL is accepted; task object is always selected by server-owned upload ID.
    assert db.one('SELECT * FROM uploads WHERE id=?', (ticket['id'],))['confirmed'] == 1


def test_invalid_audio_never_enters_paid_queue(client, monkeypatch):
    user = register(client)
    config = settings()
    config.asr_api_key = config.asr_base_url = config.asr_model = 'configured'
    config.oss_access_key_id = config.oss_access_key_secret = 'configured'
    db.execute('INSERT INTO uploads(id,user_id,object_key,filename,expected_size,created_at) VALUES(?,?,?,?,?,?)', ('bad', user['id'], 'users/bad.mp3', 'bad.mp3', 100, time.time()))
    def invalid(*args):
        raise ValueError('无效音频')
    monkeypatch.setattr(main.storage, 'validate_audio', invalid)
    assert client.post('/api/tasks', json={'upload_id': 'bad', 'title': 'bad', 'speakers': 'one'}).status_code == 422
    assert db.one('SELECT COUNT(*) n FROM tasks')['n'] == 0


def test_worker_restart_does_not_resubmit_uncertain_task(client):
    user = register(client)
    task_id, _ = seed_task(user, status='submitting')
    async def recover():
        job = asyncio.create_task(worker.run_worker())
        await asyncio.sleep(.05)
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
    asyncio.run(recover())
    row = db.one('SELECT * FROM tasks WHERE id=?', (task_id,))
    assert row['status'] == 'failed'
    assert '计费' in row['error']


def test_resume_poll_uses_saved_provider_id(client, monkeypatch):
    user = register(client)
    task_id, _ = seed_task(user, status='processing')
    db.execute('DELETE FROM segments WHERE task_id=?', (task_id,))
    db.execute('UPDATE tasks SET provider_id=?,started_at=? WHERE id=?', ('persisted-123', time.time(), task_id))
    calls = []
    async def poll(provider_id, speakers):
        calls.append(provider_id)
        return providers.normalize_segments([{'text': '重启后继续', 'begin_time': 0, 'end_time': 900}])
    async def forbidden_submit(*args):
        pytest.fail('A saved provider task must never be resubmitted')
    monkeypatch.setattr(providers, 'poll_audio', poll)
    monkeypatch.setattr(providers, 'submit_audio', forbidden_submit)
    asyncio.run(worker.process(db.one('SELECT * FROM tasks WHERE id=?', (task_id,))))
    assert calls == ['persisted-123']
    assert db.one('SELECT status FROM tasks WHERE id=?', (task_id,))['status'] == 'succeeded'


def test_provider_normalization_never_invents_timestamps():
    result = providers.normalize_segments([{'text': 'Hello world', 'begin_time': 1000, 'end_time': 500}], 'one')
    assert result[0]['start_ms'] is None and result[0]['end_ms'] is None
    assert result[0]['speaker'] == '发言人 1'


def test_provider_failure_redacts_secret_urls():
    import httpx
    request = httpx.Request('POST', 'https://provider.test/api?secret=sensitive')
    error = httpx.HTTPStatusError('secret=sensitive', request=request, response=httpx.Response(403, request=request))
    assert 'sensitive' not in providers.public_error(error)


def test_production_requires_secure_cookie_and_https():
    from app.config import Settings
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env='production', public_origin='http://site.example', cookie_secure=False)


def test_edit_invalidates_translation_added_after_original_task(client):
    user = register(client)
    task_id, segment_id = seed_task(user, mode='original')
    db.execute("UPDATE segments SET translation_status='succeeded',translation_zh='原文',translation_en='translated' WHERE id=?", (segment_id,))
    response = client.patch(f'/api/tasks/{task_id}/segments', json={'revision': 0, 'title': 'new title', 'segments': [{'id': segment_id, 'edited': '新原文'}]})
    assert response.json()['segments'][0]['translation_status'] == 'stale'
    assert client.get(f'/api/tasks/{task_id}/export?mode=bilingual').status_code == 409


def test_translation_failure_keeps_recognition_success(client, monkeypatch):
    user = register(client)
    task_id, _ = seed_task(user, mode='bilingual', status='processing')
    db.execute('DELETE FROM segments WHERE task_id=?', (task_id,))
    async def broken_translation(*args):
        raise ValueError('翻译服务暂不可用')
    monkeypatch.setattr(providers, 'translate', broken_translation)
    task = db.one('SELECT * FROM tasks WHERE id=?', (task_id,))
    asyncio.run(worker.complete(task, providers.normalize_segments([{'text': '文字完整保留'}])))
    detail = client.get(f'/api/tasks/{task_id}').json()
    assert detail['status'] == 'succeeded'
    assert detail['segments'][0]['original'] == '文字完整保留'
    assert detail['segments'][0]['translation_status'] == 'failed'
    assert client.get(f'/api/tasks/{task_id}/export').status_code == 200


class SimulatedRealtimeProvider:
    """Protocol fixture, not a substitute for a real model compatibility test."""
    def __init__(self):
        self.events = asyncio.Queue()
        self.messages = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def send(self, raw):
        event = json.loads(raw)
        self.messages.append(event)
        if event['type'] == 'session.update':
            await self.events.put({'type': 'session.updated'})
        elif event['type'] == 'input_audio_buffer.append':
            await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': '第一句话。'})
        elif event['type'] == 'session.finish':
            await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': '停止时的最后一句。'})
            await self.events.put({'type': 'session.finished'})

    async def recv(self):
        return json.dumps(await self.events.get())

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.recv()


def test_realtime_flushes_final_segment_before_done(client, monkeypatch):
    from app import realtime
    register(client)
    config = settings()
    config.realtime_url = 'wss://provider.example/realtime'
    config.realtime_model = 'protocol-fixture'
    config.realtime_api_key = 'test-only-key'
    config.public_origin = 'http://testserver'
    provider = SimulatedRealtimeProvider()
    monkeypatch.setattr(realtime.websockets, 'connect', lambda *args, **kwargs: provider)
    response = client.post('/api/realtime/sessions', json={'language': 'mixed', 'speakers': 'one'})
    assert response.status_code == 201
    task_id = response.json()['id']
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00\x00' * 1600)
        assert socket.receive_json()['segment']['original'] == '第一句话。'
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['segment']['original'] == '停止时的最后一句。'
        assert socket.receive_json()['type'] == 'done'
    detail = client.get(f'/api/tasks/{task_id}').json()
    assert detail['status'] == 'succeeded'
    assert len(detail['segments']) == 2
    assert not detail['has_audio'] and not detail['has_timestamps']
    assert not realtime.active_sessions
    session = provider.messages[0]['session']
    assert 'language' not in session['input_audio_transcription']
    assert provider.messages[-1]['type'] == 'session.finish'


def test_realtime_disconnect_keeps_confirmed_text(client, monkeypatch):
    from app import realtime
    register(client)
    config = settings()
    config.realtime_url = 'wss://provider.example/realtime'
    config.realtime_model = 'protocol-fixture'
    config.realtime_api_key = 'test-only-key'
    config.public_origin = 'http://testserver'
    provider = SimulatedRealtimeProvider()
    monkeypatch.setattr(realtime.websockets, 'connect', lambda *args, **kwargs: provider)
    task_id = client.post('/api/realtime/sessions', json={'speakers': 'one'}).json()['id']
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00\x00' * 1600)
        assert socket.receive_json()['segment']['original'] == '第一句话。'
    # Closing the context triggers a real WebSocket disconnect on the app.
    for _ in range(30):
        detail = client.get(f'/api/tasks/{task_id}').json()
        if detail['status'] == 'interrupted':
            break
        time.sleep(.01)
    assert detail['status'] == 'interrupted'
    assert detail['segments'][0]['original'] == '第一句话。'


def test_expired_unconnected_session_releases_reserved_minutes(client):
    user = register(client)
    task_id, _ = seed_task(user, status='recording')
    db.execute('UPDATE tasks SET created_at=? WHERE id=?', (time.time() - 300, task_id))
    db.execute('INSERT INTO usage_events(user_id,task_id,seconds,created_at) VALUES(?,?,?,?)', (user['id'], task_id, 1800, time.time()))
    asyncio.run(worker.cleanup())
    assert db.one('SELECT seconds FROM usage_events WHERE task_id=?', (task_id,))['seconds'] == 0
    assert db.one('SELECT status FROM tasks WHERE id=?', (task_id,))['status'] == 'interrupted'


def configure_realtime(client, monkeypatch, provider):
    from app import realtime
    register(client)
    config = settings()
    config.realtime_url = 'wss://provider.example/realtime?workspace=test'
    config.realtime_model = 'protocol-fixture'
    config.realtime_api_key = 'test-only-key'
    monkeypatch.setattr(realtime.websockets, 'connect', lambda *args, **kwargs: provider)
    return client.post('/api/realtime/sessions', json={'speakers': 'one'}).json()['id']


def test_realtime_rejected_settings_never_signal_ready(client, monkeypatch):
    class RejectedSettings(SimulatedRealtimeProvider):
        async def send(self, raw):
            if json.loads(raw)['type'] == 'session.update':
                await self.events.put({'type': 'session.created'})
                await self.events.put({'type': 'error', 'error': {'message': 'private upstream detail'}})
    task_id = configure_realtime(client, monkeypatch, RejectedSettings())
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        error = socket.receive_json()
        assert error['type'] == 'error'
        assert 'private upstream detail' not in error['message']
        assert socket.receive_json()['status'] == 'interrupted'
    assert db.one('SELECT seconds FROM usage_events WHERE task_id=?', (task_id,))['seconds'] == 0


def test_realtime_partials_stash_deltas_and_duplicate_final(client, monkeypatch):
    class TranscriptProvider(SimulatedRealtimeProvider):
        async def send(self, raw):
            kind = json.loads(raw)['type']
            if kind == 'input_audio_buffer.append':
                for event in (
                    {'type': 'conversation.item.input_audio_transcription.text', 'item_id': 'one', 'text': '', 'stash': '正在'},
                    {'type': 'response.audio_transcript.delta', 'item_id': 'two', 'delta': 'Hello'},
                    {'type': 'response.audio_transcript.delta', 'item_id': 'two', 'delta': ' world'},
                    {'type': 'response.audio_transcript.done', 'item_id': 'two', 'transcript': 'Hello world'},
                    {'type': 'response.audio_transcript.done', 'item_id': 'two', 'transcript': 'Hello world'},
                ): await self.events.put(event)
            elif kind == 'session.finish':
                await self.events.put({'type': 'session.finished'})
            else: await super().send(raw)
    task_id = configure_realtime(client, monkeypatch, TranscriptProvider())
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00\x00' * 1600)
        assert socket.receive_json()['text'] == '正在'
        assert socket.receive_json()['text'] == 'Hello'
        assert socket.receive_json()['text'] == 'Hello world'
        assert socket.receive_json()['segment']['original'] == 'Hello world'
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['status'] == 'succeeded'
    detail = client.get(f'/api/tasks/{task_id}').json()
    assert len(detail['segments']) == 1
    assert detail['duration'] == .1


@pytest.mark.parametrize('audio', [b'\x00', b'\x00' * 64002], ids=['odd-byte', 'oversized'])
def test_realtime_invalid_pcm_keeps_confirmed_text(client, monkeypatch, audio):
    task_id = configure_realtime(client, monkeypatch, SimulatedRealtimeProvider())
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00\x00' * 1600)
        assert socket.receive_json()['type'] == 'segment'
        socket.send_bytes(audio)
        assert socket.receive_json()['type'] == 'error'
        assert socket.receive_json()['status'] == 'interrupted'
    detail = client.get(f'/api/tasks/{task_id}').json()
    assert detail['segments'][0]['original'] == '第一句话。'
    assert detail['duration'] == .1


def test_realtime_provider_failure_during_finish_is_not_success(client, monkeypatch):
    class FailedTail(SimulatedRealtimeProvider):
        async def send(self, raw):
            if json.loads(raw)['type'] == 'session.finish':
                await self.events.put({'type': 'conversation.item.input_audio_transcription.failed'})
            else: await super().send(raw)
    task_id = configure_realtime(client, monkeypatch, FailedTail())
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00\x00' * 1600)
        assert socket.receive_json()['type'] == 'segment'
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['type'] == 'error'
        assert socket.receive_json()['status'] == 'interrupted'
    assert client.get(f'/api/tasks/{task_id}').json()['segments'][0]['original'] == '第一句话。'


def test_realtime_url_preserves_workspace_query():
    from app.realtime import provider_url
    assert provider_url('wss://example.test/realtime?workspace=abc&model=old', 'model+new') == 'wss://example.test/realtime?workspace=abc&model=model%2Bnew'


def test_realtime_duration_limit_finishes_and_saves_tail(client, monkeypatch):
    class QuietProvider(SimulatedRealtimeProvider):
        async def send(self, raw):
            if json.loads(raw)['type'] != 'input_audio_buffer.append':
                await super().send(raw)
    task_id = configure_realtime(client, monkeypatch, QuietProvider())
    settings().realtime_max_minutes = 1
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        for _ in range(30): socket.send_bytes(b'\x00' * 64000)
        assert socket.receive_json()['type'] == 'finishing'
        assert socket.receive_json()['segment']['original'] == '停止时的最后一句。'
        assert socket.receive_json()['status'] == 'succeeded'
    detail = client.get(f'/api/tasks/{task_id}').json()
    assert detail['duration'] == 60
    assert not detail['error']


def test_mixed_sentence_translation_uses_dominant_language(client):
    user = register(client)
    task_id, segment_id = seed_task(user, mode='bilingual')
    text = '今天讨论 project roadmap 和 API design。'
    assert providers.language_of(text) == 'mixed'
    db.execute("UPDATE segments SET original=?,language='mixed',translation_zh='中文版本',translation_en='English version',translation_status='succeeded' WHERE id=?", (text, segment_id))
    assert 'English version' in client.get(f'/api/tasks/{task_id}/export?mode=translation').text
    db.execute("UPDATE segments SET original='We will discuss the roadmap and delivery plan 今天' WHERE id=?", (segment_id,))
    assert '中文版本' in client.get(f'/api/tasks/{task_id}/export?mode=translation').text


@pytest.mark.parametrize('output', [
    {'sentence': {'text': '北京百炼识别结果。', 'begin_time': 0, 'end_time': 1200}},
    {'text': '北京百炼识别结果。'},
    {'sentences': [{'text': '北京百炼识别结果。', 'begin_time': 0, 'end_time': 1200}]},
])
def test_bailian_multimodal_protocol_and_response(client, monkeypatch, output):
    import httpx
    config = settings()
    config.asr_protocol = 'dashscope_multimodal'
    config.asr_base_url = 'https://workspace.cn-beijing.maas.aliyuncs.com/api/v1'
    config.asr_model = 'qwen-audio-3.1-asr-flash'
    config.asr_api_key = 'test-only'
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'output': output, 'request_id': 'fixture'})
    factory = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: factory(transport=httpx.MockTransport(respond), **kwargs))
    _, segments = asyncio.run(providers.submit_audio('https://example.test/recording.wav', {'language': 'zh', 'speakers': 'none', 'audio_format': 'wav'}))
    payload = json.loads(requests[0].content)
    assert requests[0].url.path.endswith('/services/aigc/multimodal-generation/generation')
    assert payload['model'] == 'qwen-audio-3.1-asr-flash'
    assert payload['parameters'] == {'format': 'wav', 'language_hints': ['zh']}
    assert requests[0].headers['X-DashScope-SSE'] == 'disable'
    assert segments[0]['original'] == '北京百炼识别结果。'
    assert (segments[0]['start_ms'] is not None) == ('text' not in output)


def test_ip_demo_allows_ip_and_exact_ssh_tunnel_origin():
    from app.config import Settings
    config = Settings(_env_file=None, app_env='ip-demo', public_origin='http://121.43.139.62')
    assert config.cookie_secure is False
    assert config.allowed_origins == {'http://121.43.139.62', 'http://127.0.0.1:8080', 'http://localhost:8080'}
    assert 'http://127.0.0.1:5173' not in config.allowed_origins
    assert 'http://attacker.example' not in config.allowed_origins


def test_production_does_not_accept_ip_demo_origins():
    from app.config import Settings
    config = Settings(_env_file=None, app_env='production', public_origin='https://tingxu.example.com', cookie_secure=True)
    assert config.allowed_origins == {'https://tingxu.example.com'}


def test_ip_demo_write_requests_use_ip_origin(client):
    config = settings()
    config.app_env = 'ip-demo'; config.public_origin = 'http://121.43.139.62'
    payload = {'username': 'demo_user', 'password': 'demo-password-88'}
    assert client.post('/api/auth/register', headers={'origin': 'http://attacker.example'}, json=payload).status_code == 403
    assert client.post('/api/auth/register', headers={'origin': 'http://121.43.139.62'}, json=payload).status_code == 201
    assert client.post('/api/auth/logout', headers={'origin': 'http://127.0.0.1:8080'}).status_code == 204
