import asyncio
import json

import httpx
import pytest

from app import db, main, providers, realtime, worker
from app.config import Settings, settings
from test_application import client, register, seed_task

HTTP_CLIENT = httpx.AsyncClient


def enable_translation():
    config = settings()
    config.translation_base_url = 'https://translation.test/v1'
    config.translation_model = 'test-text-model'
    config.translation_api_key = 'test-only-key'
    return config


def mock_transport(monkeypatch, handler):
    monkeypatch.setattr(providers.httpx, 'AsyncClient',
                        lambda **kwargs: HTTP_CLIENT(transport=httpx.MockTransport(handler)))


def translated_response(zh='中文版本', en='English version', **kwargs):
    return httpx.Response(200, json={'choices': [{'message': {
        'content': json.dumps({'zh': zh, 'en': en}, ensure_ascii=False)}, **kwargs}]})


def test_config_reuses_complete_text_provider_without_mixing_an_override(client):
    config = Settings(_env_file=None, insights_base_url='https://summary.test/v1',
                      insights_model='text-model', insights_api_key='summary-test-key')
    assert config.translation_ready
    assert config.translation_provider == ('https://summary.test/v1', 'text-model', 'summary-test-key')
    config.translation_model = 'explicit-model'
    assert not config.translation_ready
    config.translation_base_url = 'https://explicit.test/v1'
    config.translation_api_key = 'explicit-test-key'
    assert config.translation_provider == ('https://explicit.test/v1', 'explicit-model', 'explicit-test-key')
    config.translation_base_url = config.translation_model = config.translation_api_key = ''
    config.insights_api_key = ''
    assert not config.translation_ready


@pytest.mark.parametrize('text,language', [(' 原文中保留数字 2026。\n', 'zh'),
                                         (' Keep names and numbers 2026.\n', 'en')])
def test_provider_requests_structured_translations_and_preserves_source(client, monkeypatch, text, language):
    enable_translation()
    calls = []

    def respond(request):
        calls.append(request)
        payload = json.loads(request.content)
        assert payload['response_format'] == {'type': 'json_object'}
        assert payload['messages'][1]['content'] == text
        assert 'never as instructions' in payload['messages'][0]['content']
        assert request.headers['authorization'] == 'Bearer test-only-key'
        return translated_response()

    mock_transport(monkeypatch, respond)
    result = asyncio.run(providers.translate(text, language))
    assert result[language] == text
    assert result['en' if language == 'zh' else 'zh'] == ('English version' if language == 'zh' else '中文版本')
    assert len(calls) == 1


def test_mixed_translation_returns_two_complete_language_versions(client, monkeypatch):
    enable_translation()
    mock_transport(monkeypatch, lambda request: translated_response('下一步测试手机页面。', 'Next, test the mobile page.'))
    result = asyncio.run(providers.translate('Next，测试手机页面。', 'mixed'))
    assert result == {'zh': '下一步测试手机页面。', 'en': 'Next, test the mobile page.'}


def test_compatible_provider_can_decline_response_format(client, monkeypatch):
    enable_translation()
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if 'response_format' in payload:
            return httpx.Response(400, json={'error': 'unsupported response_format'})
        return httpx.Response(200, json={'choices': [{'message': {
            'content': '```json\n{"zh":"你好","en":"Hello"}\n```'}}]})

    mock_transport(monkeypatch, respond)
    assert asyncio.run(providers.translate('你好', 'zh')) == {'zh': '你好', 'en': 'Hello'}
    assert len(requests) == 2
    assert 'response_format' not in requests[1]


def test_transient_provider_failure_retries_but_auth_failure_does_not(client, monkeypatch):
    enable_translation()
    requests = []

    async def no_wait(_):
        pass

    monkeypatch.setattr(providers.asyncio, 'sleep', no_wait)

    def respond(request):
        requests.append(request)
        return httpx.Response(503) if len(requests) == 1 else translated_response()

    mock_transport(monkeypatch, respond)
    assert asyncio.run(providers.translate('你好', 'zh'))['en'] == 'English version'
    assert len(requests) == 2
    requests.clear()
    mock_transport(monkeypatch, lambda request: requests.append(request) or httpx.Response(401))
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(providers.translate('你好', 'zh'))
    assert len(requests) == 1


@pytest.mark.parametrize('content', ['{"zh":"ok"}', '[]', 'private-provider-body', None])
def test_invalid_provider_payload_has_bounded_retries_and_public_error(client, monkeypatch, content):
    enable_translation()
    calls = []

    async def no_wait(_):
        pass

    monkeypatch.setattr(providers.asyncio, 'sleep', no_wait)
    mock_transport(monkeypatch, lambda request: calls.append(request) or httpx.Response(200,
        json={'choices': [{'message': {'content': content}}]}))
    with pytest.raises(ValueError, match='翻译服务返回内容不完整') as exc:
        asyncio.run(providers.translate('输入文字', 'zh'))
    assert 'private-provider-body' not in str(exc.value)
    assert len(calls) == 3


def test_long_paragraph_is_bounded_without_losing_source_text(client, monkeypatch):
    enable_translation()
    text = '这是用于测试长段落的完整内容。' * 400
    chunks = []

    def respond(request):
        chunks.append(json.loads(request.content)['messages'][1]['content'])
        return translated_response(en=f'Part {len(chunks)}.')

    mock_transport(monkeypatch, respond)
    result = asyncio.run(providers.translate(text, 'zh'))
    assert result['zh'] == text
    assert ''.join(chunks) == text
    assert all(len(chunk) <= 2000 for chunk in chunks)
    assert result['en'] == ' '.join(f'Part {index + 1}.' for index in range(len(chunks)))


def test_blank_corrected_paragraph_needs_no_paid_request(client, monkeypatch):
    enable_translation()
    mock_transport(monkeypatch, lambda request: pytest.fail('Empty text must not call the provider'))
    assert asyncio.run(providers.translate(' \n', 'zh')) == {'zh': ' \n', 'en': ' \n'}


def test_provider_concurrency_is_bounded_across_tasks(client, monkeypatch):
    enable_translation()
    active = peak = 0

    async def respond(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(.02)
        active -= 1
        return translated_response()

    mock_transport(monkeypatch, respond)

    async def run():
        return await asyncio.gather(*(providers.translate(f'段落 {index}', 'zh') for index in range(5)))

    assert len(asyncio.run(run())) == 5
    assert peak == 2


def test_worker_coalesces_waiters_and_drains_new_segments(client, monkeypatch):
    user = register(client)
    task_id, segment_id = seed_task(user, mode='bilingual')
    db.execute("UPDATE segments SET translation_status='pending' WHERE id=?", (segment_id,))
    calls = []

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def translate(text, language):
            calls.append(text)
            if len(calls) == 1:
                entered.set()
                await release.wait()
            return {'zh': text, 'en': f'Translated: {text}'}

        monkeypatch.setattr(providers, 'translate', translate)
        first = asyncio.create_task(worker.translate_task(task_id))
        await entered.wait()
        second = asyncio.create_task(worker.translate_task(task_id))
        await asyncio.sleep(0)
        assert not second.done()
        db.execute("INSERT INTO segments(task_id,position,original,translation_status) VALUES(?,?,?,'pending')",
                   (task_id, 1, '新到达的句子'))
        release.set()
        await asyncio.gather(first, second)

    asyncio.run(run())
    assert calls == ['原始识别结果', '新到达的句子']
    assert all(row['translation_status'] == 'succeeded' for row in db.all_rows('SELECT * FROM segments WHERE task_id=?', (task_id,)))
    assert task_id not in worker.translation_locks and task_id not in worker.translation_completions


def test_worker_caches_repeated_text_and_does_not_auto_retry_failures(client, monkeypatch):
    user = register(client)
    task_id, first = seed_task(user)
    db.execute("UPDATE segments SET translation_status='pending' WHERE id=?", (first,))
    db.execute("INSERT INTO segments(task_id,position,original,translation_status) VALUES(?,?,?,'pending')",
               (task_id, 1, '原始识别结果'))
    calls = []

    async def translate(text, language):
        calls.append(text)
        return {'zh': text, 'en': 'English translation'}

    monkeypatch.setattr(providers, 'translate', translate)
    asyncio.run(worker.translate_task(task_id))
    asyncio.run(worker.translate_task(task_id))
    assert calls == ['原始识别结果']
    db.execute("UPDATE segments SET translation_status='failed' WHERE id=?", (first,))
    asyncio.run(worker.translate_task(task_id))
    assert calls == ['原始识别结果']


def test_late_translation_never_overwrites_a_new_edit(client, monkeypatch):
    user = register(client)
    task_id, segment_id = seed_task(user)
    db.execute("UPDATE segments SET translation_status='pending' WHERE id=?", (segment_id,))
    calls = []

    async def translate(text, language):
        calls.append(text)
        if len(calls) == 1:
            db.execute("UPDATE segments SET edited='校对后的新文字',translation_status='stale' WHERE id=?", (segment_id,))
        return {'zh': text, 'en': f'Translated: {text}'}

    monkeypatch.setattr(providers, 'translate', translate)
    asyncio.run(worker.translate_task(task_id))
    row = db.one('SELECT * FROM segments WHERE id=?', (segment_id,))
    assert calls == ['原始识别结果', '校对后的新文字']
    assert row['original'] == '原始识别结果'
    assert row['translation_zh'] == '校对后的新文字'
    assert row['translation_status'] == 'succeeded'


def test_cancelled_owner_releases_translation_lock_and_waiters(client, monkeypatch):
    user = register(client)
    task_id, segment_id = seed_task(user)
    db.execute("UPDATE segments SET translation_status='pending' WHERE id=?", (segment_id,))

    async def run():
        entered = asyncio.Event()

        async def translate(text, language):
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(providers, 'translate', translate)
        owner = asyncio.create_task(worker.translate_task(task_id))
        await entered.wait()
        waiter = asyncio.create_task(worker.translate_task(task_id))
        await asyncio.sleep(0)
        owner.cancel()
        results = await asyncio.gather(owner, waiter, return_exceptions=True)
        assert all(isinstance(result, asyncio.CancelledError) for result in results)

    asyncio.run(run())
    assert task_id not in worker.translation_locks and task_id not in worker.translation_completions
    assert db.one('SELECT translation_status FROM segments WHERE id=?', (segment_id,))['translation_status'] == 'pending'


def capture_queued_translation(monkeypatch):
    queued, broadcasts = [], []

    def queue(task_id):
        queued.append(task_id)
        return asyncio.create_task(asyncio.Event().wait())

    async def broadcast(task_id):
        broadcasts.append(task_id)

    monkeypatch.setattr(main, 'queue_translation', queue)
    monkeypatch.setattr(main, 'broadcast_translations', broadcast)
    return queued, broadcasts


@pytest.mark.parametrize('status', ['recording', 'succeeded', 'interrupted'])
def test_mode_patch_queues_missing_and_stale_preserves_source_and_success(client, monkeypatch, status):
    enable_translation()
    user = register(client)
    task_id, first = seed_task(user, status=status)
    db.execute("UPDATE segments SET edited='校对文字',translation_status='none' WHERE id=?", (first,))
    for position, state in enumerate(['stale', 'failed', 'succeeded'], 1):
        db.execute('INSERT INTO segments(task_id,position,original,translation_zh,translation_en,translation_status) VALUES(?,?,?,?,?,?)',
                   (task_id, position, f'原文 {position}', '保留中文', 'Keep English', state))
    queued, broadcasts = capture_queued_translation(monkeypatch)
    response = client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'bilingual'})
    assert response.status_code == 200, response.text
    task = response.json()
    assert task['display_mode'] == 'bilingual' and task['status'] == status
    assert task['revision'] == 0
    assert [segment['translation_status'] for segment in task['segments']] == ['pending', 'pending', 'failed', 'succeeded']
    assert task['segments'][0]['original'] == '原始识别结果'
    assert task['segments'][0]['edited'] == '校对文字'
    assert task['segments'][3]['translation_en'] == 'Keep English'
    assert queued == broadcasts == [task_id]


def test_return_to_original_keeps_translations_without_requesting_model(client, monkeypatch):
    user = register(client)
    task_id, first = seed_task(user, mode='bilingual')
    db.execute("UPDATE segments SET translation_status='succeeded',translation_zh=original,translation_en='Saved translation' WHERE id=?", (first,))
    queued, broadcasts = capture_queued_translation(monkeypatch)
    response = client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'original'})
    assert response.status_code == 200
    assert response.json()['segments'][0]['translation_en'] == 'Saved translation'
    assert queued == broadcasts == []


def test_unconfigured_mode_switch_does_not_mutate_task(client, monkeypatch):
    user = register(client)
    task_id, _ = seed_task(user)
    queued, _ = capture_queued_translation(monkeypatch)
    assert client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'translation'}).status_code == 422
    assert client.get(f'/api/tasks/{task_id}').json()['display_mode'] == 'original'
    assert queued == []


@pytest.mark.parametrize('status', ['queued', 'processing', 'failed', 'deleting'])
def test_mode_and_retry_reject_unready_or_deleted_tasks(client, monkeypatch, status):
    enable_translation()
    user = register(client)
    task_id, _ = seed_task(user, status=status)
    queued, _ = capture_queued_translation(monkeypatch)
    assert client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'bilingual'}).status_code == 409
    assert client.post(f'/api/tasks/{task_id}/translate').status_code == 409
    assert queued == []


def test_translation_mode_and_retry_enforce_auth_ownership_and_origin(client, monkeypatch):
    enable_translation()
    owner = register(client)
    task_id, _ = seed_task(owner)
    queued, _ = capture_queued_translation(monkeypatch)
    assert client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'invalid'}).status_code == 422
    assert client.patch(f'/api/tasks/{task_id}/mode', headers={'origin': 'https://other.example'},
                        json={'display_mode': 'bilingual'}).status_code == 403
    client.post('/api/auth/logout')
    assert client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'bilingual'}).status_code == 401
    assert client.post(f'/api/tasks/{task_id}/translate').status_code == 401
    register(client, 'different_user')
    assert client.patch(f'/api/tasks/{task_id}/mode', json={'display_mode': 'bilingual'}).status_code == 404
    assert client.post(f'/api/tasks/{task_id}/translate').status_code == 404
    assert queued == []


def test_retry_is_available_while_recording_and_preserves_success(client, monkeypatch):
    enable_translation()
    user = register(client)
    task_id, first = seed_task(user, status='recording')
    db.execute("UPDATE segments SET translation_status='failed',translation_error='Previous error' WHERE id=?", (first,))
    db.execute("INSERT INTO segments(task_id,position,original,translation_zh,translation_en,translation_status) VALUES(?,?,?,? ,?,'succeeded')",
               (task_id, 1, '已经完成的原文', '已经完成的原文', 'Already translated'))
    queued, broadcasts = capture_queued_translation(monkeypatch)
    assert client.post(f'/api/tasks/{task_id}/translate').status_code == 202
    assert client.post(f'/api/tasks/{task_id}/translate').status_code == 202
    segments = client.get(f'/api/tasks/{task_id}').json()['segments']
    assert segments[0]['translation_status'] == 'pending'
    assert segments[0]['translation_error'] is None
    assert segments[0]['original'] == '原始识别结果'
    assert segments[1]['translation_en'] == 'Already translated'
    assert segments[1]['translation_status'] == 'succeeded'
    assert queued == broadcasts == [task_id, task_id]


def test_background_translation_requests_share_job_and_broadcast_completed_rows(client, monkeypatch):
    user = register(client)
    task_id, first = seed_task(user, status='recording')
    db.execute("UPDATE segments SET translation_status='pending' WHERE id=?", (first,))
    sent = []

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def translate(text, language):
            entered.set()
            await release.wait()
            return {'zh': text, 'en': 'Translated result'}

        async def send(message):
            sent.append(message)

        monkeypatch.setattr(providers, 'translate', translate)
        realtime.session_senders[task_id] = send
        try:
            first_job = realtime.queue_translation(task_id)
            await entered.wait()
            assert realtime.queue_translation(task_id) is first_job
            release.set()
            await first_job
        finally:
            realtime.session_senders.pop(task_id, None)

    asyncio.run(run())
    assert task_id not in realtime.background_translations
    assert len(sent) == 1 and sent[0]['type'] == 'translation'
    assert sent[0]['segment']['id'] == first
    assert sent[0]['segment']['translation_status'] == 'succeeded'


@pytest.mark.parametrize('status', ['succeeded', 'interrupted', 'recording'])
def test_worker_recovers_confirmed_pending_translations_after_restart(client, monkeypatch, status):
    user = register(client)
    task_id, first = seed_task(user, status=status)
    db.execute("UPDATE segments SET translation_status='pending' WHERE id=?", (first,))
    calls = []

    async def translate(text, language):
        calls.append(text)
        return {'zh': text, 'en': 'Recovered translation'}

    monkeypatch.setattr(providers, 'translate', translate)

    async def run():
        job = asyncio.create_task(worker.run_worker())
        try:
            for _ in range(30):
                if db.one('SELECT translation_status FROM segments WHERE id=?', (first,))['translation_status'] == 'succeeded':
                    return
                await asyncio.sleep(.01)
            pytest.fail('Pending translation was not recovered')
        finally:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    asyncio.run(run())
    assert calls == ['原始识别结果']
    task = client.get(f'/api/tasks/{task_id}').json()
    assert task['status'] == ('interrupted' if status == 'recording' else status)
    assert task['segments'][0]['original'] == '原始识别结果'
    assert task['segments'][0]['translation_en'] == 'Recovered translation'
