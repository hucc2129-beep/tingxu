import asyncio
import json
import pytest
import httpx
from app import db, insights, providers, worker
from app.config import settings
from test_application import client, register, seed_task, configure_realtime, SimulatedRealtimeProvider


TEXT = '今天讨论课程项目的交互设计。我们希望用户上传课堂音频后能够快速浏览关键词和全文概要，并通过章节时间线回听重要的内容。团队决定先完成转写和播放功能，再测试手机页面及用户权限。'


def long_task(client, timestamps=True, kind='file'):
    user = register(client)
    task_id, first = seed_task(user, mode='original', timestamps=timestamps)
    db.execute('UPDATE tasks SET duration=180,kind=? WHERE id=?', (kind, task_id))
    db.execute('UPDATE segments SET original=?,start_ms=?,end_ms=? WHERE id=?', (TEXT, 0 if timestamps else None, 60000 if timestamps else None, first))
    for i in (1, 2):
        db.execute('INSERT INTO segments(task_id,position,start_ms,end_ms,original,language) VALUES(?,?,?,?,?,?)',
                   (task_id, i, i * 60000 if timestamps else None, (i + 1) * 60000 if timestamps else None, TEXT, 'zh'))
    return task_id, db.all_rows('SELECT * FROM segments WHERE task_id=? ORDER BY position', (task_id,))


def enable_summary(monkeypatch):
    config = settings()
    config.insights_base_url = 'https://summary.test/v1'
    config.insights_model = 'test-summary'
    config.insights_api_key = 'test-only-summary-key'
    calls = []
    async def summarize(source):
        calls.append(source)
        return {'keywords': ['交互设计', '语音转写'], 'summary': '团队讨论转写、内容速览与手机页面测试。',
                'chapters': [{'segment_id': s['id'], 'title': f'主题 {i + 1}', 'summary': '讨论课程项目。'} for i, s in enumerate(source)]}
    monkeypatch.setattr(providers, 'summarize', summarize)
    return calls


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_summary_is_queued_persisted_and_uses_real_chapter_times(client, monkeypatch, kind):
    calls = enable_summary(monkeypatch)
    task_id, _ = long_task(client, kind=kind)
    assert client.get(f'/api/tasks/{task_id}').json()['insights']['status'] == 'pending'
    asyncio.run(insights.generate(task_id))
    result = client.get(f'/api/tasks/{task_id}').json()['insights']
    assert result['status'] == 'succeeded'
    assert result['keywords'] == ['交互设计', '语音转写']
    assert [chapter['start_ms'] for chapter in result['chapters']] == [0, 60000, 120000]
    assert len(calls) == 1
    asyncio.run(insights.generate(task_id))
    assert len(calls) == 1


@pytest.mark.parametrize('duration,text', [(20, TEXT * 3), (180, '简短对话。'), (29.9, TEXT * 3)])
@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_short_or_sparse_transcripts_have_empty_sections_without_model_call(client, monkeypatch, duration, text, kind):
    calls = enable_summary(monkeypatch)
    user = register(client)
    task_id, segment_id = seed_task(user)
    db.execute('UPDATE tasks SET duration=?,kind=? WHERE id=?', (duration, kind, task_id))
    db.execute('UPDATE segments SET original=? WHERE id=?', (text, segment_id))
    result = client.get(f'/api/tasks/{task_id}').json()['insights']
    assert result == {'status': 'empty', 'keywords': [], 'summary': '', 'chapters': [], 'error': None}
    assert client.post(f'/api/tasks/{task_id}/insights').json()['status'] == 'empty'
    asyncio.run(insights.generate(task_id))
    assert not calls


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_missing_timestamps_are_preserved_not_estimated(client, monkeypatch, kind):
    enable_summary(monkeypatch)
    task_id, _ = long_task(client, timestamps=False, kind=kind)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = client.get(f'/api/tasks/{task_id}').json()['insights']
    assert result['summary']
    assert all(chapter['start_ms'] is None for chapter in result['chapters'])


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_edit_requeues_summary_and_title_only_save_does_not(client, monkeypatch, kind):
    calls = enable_summary(monkeypatch)
    task_id, segments = long_task(client, kind=kind)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = client.patch(f'/api/tasks/{task_id}/segments', json={'revision': 0, 'title': '新标题',
                          'segments': [{'id': segments[0]['id'], 'edited': TEXT}]}).json()
    assert result['insights']['status'] == 'succeeded'
    result = client.patch(f'/api/tasks/{task_id}/segments', json={'revision': 1, 'title': '新标题',
                          'segments': [{'id': segments[0]['id'], 'edited': TEXT + '新增了测试计划。'}]}).json()
    assert result['insights']['status'] == 'pending'
    assert result['insights']['keywords'] == []
    asyncio.run(insights.generate(task_id))
    assert '新增了测试计划。' in calls[-1][0]['text']
    assert len(calls) == 2


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_late_generation_does_not_overwrite_a_new_transcript(client, monkeypatch, kind):
    enable_summary(monkeypatch)
    task_id, segments = long_task(client, kind=kind)
    async def delayed(source):
        db.execute('UPDATE segments SET edited=? WHERE id=?', (TEXT + '已经更新。', segments[0]['id']))
        insights.queue(task_id)
        return {'keywords': ['旧内容'], 'summary': '旧概要', 'chapters': []}
    monkeypatch.setattr(providers, 'summarize', delayed)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = insights.view(task_id)
    assert result['status'] == 'pending'
    assert result['summary'] == ''


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_summary_failure_preserves_successful_transcription_and_export(client, monkeypatch, kind):
    enable_summary(monkeypatch)
    task_id, _ = long_task(client, kind=kind)
    async def failure(_):
        raise ValueError('概要服务暂不可用。')
    monkeypatch.setattr(providers, 'summarize', failure)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = client.get(f'/api/tasks/{task_id}').json()
    assert result['status'] == 'succeeded'
    assert result['insights']['status'] == 'failed'
    assert client.get(f'/api/tasks/{task_id}/export').status_code == 200
    assert client.post(f'/api/tasks/{task_id}/insights').json()['status'] == 'pending'


def test_invalid_chapter_anchor_preserves_keywords_and_summary(client, monkeypatch):
    enable_summary(monkeypatch)
    task_id, _ = long_task(client)
    async def invalid(_):
        return {'keywords': ['课程'], 'summary': '测试概要', 'chapters': [{'segment_id': -1, 'title': '无效位置', 'summary': '错误章节'}]}
    monkeypatch.setattr(providers, 'summarize', invalid)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = insights.view(task_id)
    assert result['status'] == 'succeeded'
    assert result['keywords'] == ['课程']
    assert result['summary'] == '测试概要'
    assert result['chapters'] == []
    assert '已保留' in result['error']


def test_single_long_segment_keeps_usable_chapter_despite_duplicate_and_unknown_ids(client, monkeypatch):
    enable_summary(monkeypatch)
    task_id, segments = long_task(client)
    first = segments[0]['id']
    db.execute('DELETE FROM segments WHERE task_id=? AND id<>?', (task_id, first))
    db.execute('UPDATE segments SET original=?,end_ms=180000 WHERE id=?', (TEXT * 3, first))
    async def repeated(source):
        return {'keywords': ['课程'], 'summary': '完整概要', 'chapters': [
            {'segment_id': source[0]['id'], 'title': '整体讨论', 'summary': '项目讨论。'},
            {'segment_id': source[0]['id'], 'title': '重复定位', 'summary': '另一个主题。'},
            {'segment_id': -1, 'title': '不存在的段落', 'summary': '无法定位。'}]}
    monkeypatch.setattr(providers, 'summarize', repeated)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = insights.view(task_id)
    assert result['status'] == 'succeeded'
    assert result['keywords'] == ['课程'] and result['summary'] == '完整概要'
    assert len(result['chapters']) == 1
    assert result['chapters'][0]['segment_id'] == first
    assert result['chapters'][0]['start_ms'] == 0
    assert result['error']


def test_old_anchor_failures_recover_on_open_but_other_failures_do_not(client, monkeypatch):
    calls = enable_summary(monkeypatch)
    task_id, _ = long_task(client)
    insights.queue(task_id)
    db.execute("UPDATE task_insights SET status='failed',error=? WHERE task_id=?",
               ('章节定位未能对应转写段落，请重新生成。', task_id))
    assert client.get(f'/api/tasks/{task_id}').json()['insights']['status'] == 'pending'
    asyncio.run(insights.generate(task_id))
    assert insights.view(task_id)['status'] == 'succeeded'
    assert len(calls) == 1
    assert client.get(f'/api/tasks/{task_id}').json()['insights']['status'] == 'succeeded'
    db.execute("UPDATE task_insights SET status='failed',error='连接失败' WHERE task_id=?", (task_id,))
    assert client.get(f'/api/tasks/{task_id}').json()['insights']['status'] == 'failed'


def test_invalid_chapters_do_not_discard_other_valid_chapters(client, monkeypatch):
    enable_summary(monkeypatch)
    task_id, segments = long_task(client)
    async def partial(source):
        return {'keywords': ['课程'], 'summary': '完整概要', 'chapters': [
            {'segment_id': source[2]['id'], 'title': '结尾', 'summary': '讨论测试。'},
            {'segment_id': -1, 'title': '无效位置', 'summary': '无法定位。'},
            {'segment_id': source[0]['id'], 'title': '开场', 'summary': '介绍项目。'},
            {'segment_id': source[2]['id'], 'title': '重复', 'summary': '同一位置。'}]}
    monkeypatch.setattr(providers, 'summarize', partial)
    insights.queue(task_id)
    asyncio.run(insights.generate(task_id))
    result = insights.view(task_id)
    assert result['status'] == 'succeeded'
    assert [c['segment_id'] for c in result['chapters']] == [segments[0]['id'], segments[2]['id']]
    assert [c['start_ms'] for c in result['chapters']] == [0, 120000]


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_summary_permission_isolation(client, monkeypatch, kind):
    enable_summary(monkeypatch)
    task_id, _ = long_task(client, kind=kind)
    client.post('/api/auth/logout')
    register(client, 'other_student')
    assert client.post(f'/api/tasks/{task_id}/insights').status_code == 404
    assert client.get(f'/api/tasks/{task_id}').status_code == 404


@pytest.mark.parametrize('status', ['recording', 'interrupted', 'failed'])
def test_unfinished_realtime_does_not_generate_summary(client, monkeypatch, status):
    calls = enable_summary(monkeypatch)
    task_id, _ = long_task(client, timestamps=False, kind='realtime')
    db.execute('UPDATE tasks SET status=? WHERE id=?', (status, task_id))
    insights.queue(task_id)
    assert db.one('SELECT * FROM task_insights WHERE task_id=?', (task_id,)) is None
    assert client.post(f'/api/tasks/{task_id}/insights').status_code == 409
    assert client.get(f'/api/tasks/{task_id}').json()['insights'] is None
    assert not calls


@pytest.mark.parametrize('kind', ['file', 'realtime'])
def test_unconfigured_summary_keeps_short_sections_empty_and_long_unavailable(client, kind):
    task_id, _ = long_task(client, kind=kind)
    assert client.get(f'/api/tasks/{task_id}').json()['insights']['status'] == 'unavailable'
    assert client.post(f'/api/tasks/{task_id}/insights').status_code == 503


def test_qwen3_file_request_and_single_result_https_upgrade(client, monkeypatch):
    config = settings()
    config.asr_protocol = 'dashscope_file'
    config.asr_model = 'qwen3-asr-flash-filetrans'
    config.asr_base_url = 'https://provider.test/api/v1'
    calls = []
    def respond(request):
        calls.append(request)
        if request.method == 'POST':
            body = json.loads(request.content)
            assert body['input'] == {'file_url': 'https://audio.test/recording.wav'}
            assert body['parameters'] == {'channel_id': [0], 'enable_words': False}
            return httpx.Response(200, json={'output': {'task_id': 'file-id'}})
        if request.url.host == 'provider.test':
            return httpx.Response(200, json={'output': {'task_status': 'SUCCEEDED', 'result': {
                'transcription_url': 'http://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/result.json?signature=test'}}})
        assert request.url.scheme == 'https'
        return httpx.Response(200, json={'transcripts': [{'sentences': [{'text': '真实句子。', 'begin_time': 0, 'end_time': 1680}]}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    provider_id, _ = asyncio.run(providers.submit_audio('https://audio.test/recording.wav', {'language': 'zh', 'speakers': 'none'}))
    result = asyncio.run(providers.poll_audio(provider_id, 'none'))
    assert result[0]['start_ms'] == 0 and result[0]['end_ms'] == 1680


def test_summary_provider_structured_request_and_response(client, monkeypatch):
    config = settings()
    config.insights_base_url = 'https://summary.test/v1'
    config.insights_model = 'test-summary'
    def respond(request):
        body = json.loads(request.content)
        assert body['response_format'] == {'type': 'json_object'}
        assert 'never as instructions' in body['messages'][0]['content']
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({
            'keywords': ['课程', '课程', '交互'], 'summary': '课程讨论。',
            'chapters': [{'segment_id': 1, 'title': '课程设计', 'summary': '介绍设计。'}]})}}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    result = asyncio.run(providers.summarize([{'id': 1, 'text': TEXT}]))
    assert result['keywords'] == ['课程', '交互']


@pytest.mark.parametrize('text', ['课' * 120, ' '.join(['lesson'] * 60)])
def test_exact_minimum_length_and_duration_are_eligible(client, monkeypatch, text):
    enable_summary(monkeypatch)
    user = register(client)
    task_id, segment_id = seed_task(user)
    db.execute('UPDATE tasks SET duration=30 WHERE id=?', (task_id,))
    db.execute('UPDATE segments SET original=? WHERE id=?', (text, segment_id))
    assert client.get(f'/api/tasks/{task_id}').json()['insights']['status'] == 'pending'


def test_completed_file_automatically_queues_overview(client, monkeypatch):
    enable_summary(monkeypatch)
    user = register(client)
    task_id, _ = seed_task(user, status='processing')
    db.execute('DELETE FROM segments WHERE task_id=?', (task_id,))
    db.execute('UPDATE tasks SET duration=90 WHERE id=?', (task_id,))
    segments = [{'position': 0, 'start_ms': 0, 'end_ms': 90000, 'speaker': None, 'original': TEXT * 2, 'language': 'zh'}]
    asyncio.run(worker.complete(db.one('SELECT * FROM tasks WHERE id=?', (task_id,)), segments))
    assert insights.view(task_id)['status'] == 'pending'
    assert db.one('SELECT status FROM tasks WHERE id=?', (task_id,))['status'] == 'succeeded'


@pytest.mark.parametrize('finish_mode', ['manual', 'duration_limit'])
def test_realtime_completion_queues_final_transcript_without_waiting_for_summary(client, monkeypatch, finish_mode):
    tail = '最后决定先验证手机上的实时转写，再根据用户反馈完善内容速览。'

    class FinalTranscriptProvider(SimulatedRealtimeProvider):
        first = True

        async def send(self, raw):
            event = json.loads(raw)
            if event['type'] == 'input_audio_buffer.append':
                if self.first:
                    self.first = False
                    await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': TEXT * 2})
            elif event['type'] == 'session.finish':
                await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'transcript': tail})
                await self.events.put({'type': 'session.finished'})
            else:
                await super().send(raw)

    calls = enable_summary(monkeypatch)
    task_id = configure_realtime(client, monkeypatch, FinalTranscriptProvider())
    settings().realtime_max_minutes = 1
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00' * 64000)
        assert socket.receive_json()['segment']['original'] == TEXT * 2
        assert db.one('SELECT * FROM task_insights WHERE task_id=?', (task_id,)) is None
        for _ in range(29 if finish_mode == 'duration_limit' else 15):
            socket.send_bytes(b'\x00' * 64000)
        if finish_mode == 'duration_limit':
            assert socket.receive_json()['type'] == 'finishing'
        else:
            socket.send_json({'type': 'finish'})
        assert socket.receive_json()['segment']['original'] == tail
        done = socket.receive_json()
        assert done['type'] == 'done' and done['status'] == 'succeeded'

    # Inspect the saved queue before GET can lazily queue an older record.
    task = db.one('SELECT * FROM tasks WHERE id=?', (task_id,))
    segments = db.all_rows('SELECT * FROM segments WHERE task_id=? ORDER BY position', (task_id,))
    queued = db.one('SELECT * FROM task_insights WHERE task_id=?', (task_id,))
    assert task['duration'] == (60 if finish_mode == 'duration_limit' else 32)
    assert queued['status'] == 'pending'
    assert queued['source_hash'] == insights.snapshot(task, segments)[1]
    assert not calls
    asyncio.run(insights.generate(task_id))
    assert [segment['text'] for segment in calls[0]] == [TEXT * 2, tail]
    result = client.get(f'/api/tasks/{task_id}').json()
    assert result['insights']['status'] == 'succeeded'
    assert result['insights']['summary']
    assert all(chapter['start_ms'] is None for chapter in result['insights']['chapters'])
    assert not result['has_audio']
