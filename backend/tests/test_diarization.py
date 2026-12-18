import asyncio
import json
import time
import httpx
import pytest
from app import db, main, providers, worker
from app.config import settings
from test_application import client, register, seed_task


def enable_auto():
    config = settings()
    config.asr_protocol = 'dashscope_file'
    config.asr_base_url = 'https://provider.test/api/v1'
    config.asr_model = 'qwen3-asr-flash-filetrans'
    config.asr_diarization_model = 'paraformer-v2'
    config.asr_api_key = 'test-only-key'
    config.oss_access_key_id = config.oss_access_key_secret = 'test-only-storage'
    return config


def upload_for(user):
    db.execute('INSERT INTO uploads(id,user_id,object_key,filename,expected_size,created_at) VALUES(?,?,?,?,?,?)',
               ('audio-upload', user['id'], 'users/audio.mp3', 'audio.mp3', 100, time.time()))
    return {'upload_id': 'audio-upload', 'title': '自动识别测试'}


@pytest.mark.parametrize('mode,model,input_key', [('auto', 'paraformer-v2', 'file_urls'), ('one', 'qwen3-asr-flash-filetrans', 'file_url')])
def test_auto_selects_diarization_model_without_an_assumed_count(client, monkeypatch, mode, model, input_key):
    enable_auto()
    def respond(request):
        body = json.loads(request.content)
        assert body['model'] == model
        assert body['input'] == {input_key: ['https://audio.test/file.mp3'] if mode == 'auto' else 'https://audio.test/file.mp3'}
        if mode == 'auto':
            assert body['parameters']['diarization_enabled'] is True
            assert body['parameters']['language_hints'] == ['zh', 'en']
            assert 'speaker_count' not in body['parameters']
        else:
            assert 'diarization_enabled' not in body['parameters']
            assert body['parameters']['enable_words'] is False
        return httpx.Response(200, json={'output': {'task_id': 'provider-job'}})
    original = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    provider_id, segments = asyncio.run(providers.submit_audio('https://audio.test/file.mp3', {'language': 'mixed', 'speakers': mode}))
    assert provider_id == 'provider-job' and segments is None


def test_auto_labels_real_ids_consistently_without_counting_unknown_speech():
    source = [{'text': 'hello', 'begin_time': i * 1000, 'end_time': (i + 1) * 1000, 'speaker_id': identity}
              for i, identity in enumerate([4, 0, '4', -1, None, '00', True, 'unknown'])]
    result = providers.normalize_segments(source, 'auto')
    assert [s['speaker'] for s in result] == ['发言人 1', '发言人 2', '发言人 1', None, None, '发言人 2', None, None]
    assert [s['start_ms'] for s in result] == list(range(0, 8000, 1000))
    assert all(s['speaker'] is None for s in providers.normalize_segments(source, 'none'))
    assert all(s['speaker'] == '发言人 1' for s in providers.normalize_segments(source, 'one'))


def test_default_auto_task_persists_speakers_count_timestamps_and_exports(client, monkeypatch):
    enable_auto()
    user = register(client)
    payload = upload_for(user)
    monkeypatch.setattr(main.storage, 'validate_audio', lambda *args: 40)
    monkeypatch.setattr(worker.storage, 'audio_url', lambda *args: 'https://audio.test/file.mp3')
    calls = []
    def respond(request):
        calls.append(request)
        if request.method == 'POST':
            body = json.loads(request.content)
            assert body['model'] == 'paraformer-v2'
            assert body['parameters']['diarization_enabled'] is True
            assert 'speaker_count' not in body['parameters']
            return httpx.Response(200, json={'output': {'task_id': 'saved-job'}})
        if request.url.host == 'provider.test':
            return httpx.Response(200, json={'output': {'task_status': 'SUCCEEDED', 'results': [{
                'transcription_url': 'https://result.oss-cn-beijing.aliyuncs.com/result.json'}]}})
        return httpx.Response(200, json={'transcripts': [{'sentences': [
            {'text': '你好，我们开始讨论。', 'begin_time': 0, 'end_time': 10000, 'speaker_id': 7},
            {'text': '好的，我来介绍方案。', 'begin_time': 10000, 'end_time': 20000, 'speaker_id': 2},
            {'text': '谢谢，我们继续。', 'begin_time': 20000, 'end_time': 30000, 'speaker_id': 7}]}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    assert client.get('/api/capabilities').json()['diarization'] is True
    response = client.post('/api/tasks', json=payload)
    assert response.status_code == 201, response.text
    task_id = response.json()['id']
    assert db.one('SELECT speakers FROM tasks WHERE id=?', (task_id,))['speakers'] == 'auto'
    assert client.get(f'/api/tasks/{task_id}').json()['speaker_count'] is None
    asyncio.run(worker.process(db.one('SELECT * FROM tasks WHERE id=?', (task_id,))))
    snapshot = json.loads(db.one('SELECT provider_settings FROM tasks WHERE id=?', (task_id,))['provider_settings'])
    assert snapshot['model'] == 'paraformer-v2' and snapshot['speakers'] == 'auto'
    asyncio.run(worker.process(db.one('SELECT * FROM tasks WHERE id=?', (task_id,))))
    result = client.get(f'/api/tasks/{task_id}').json()
    assert result['status'] == 'succeeded' and result['speaker_count'] == 2
    assert [s['speaker'] for s in result['segments']] == ['发言人 1', '发言人 2', '发言人 1']
    assert result['has_timestamps'] is True
    assert '发言人 2：' in client.get(f'/api/tasks/{task_id}/export').text
    assert '00:00:10,000 --> 00:00:20,000' in client.get(f'/api/tasks/{task_id}/export?format=srt').text
    assert sum(request.method == 'POST' for request in calls) == 1


@pytest.mark.parametrize('mode', ['two', 'many'])
def test_manual_multi_speaker_choices_remain_unavailable(client, monkeypatch, mode):
    enable_auto()
    payload = upload_for(register(client))
    payload['speakers'] = mode
    monkeypatch.setattr(main.storage, 'validate_audio', lambda *args: pytest.fail('Do not inspect audio for an unavailable option'))
    assert client.post('/api/tasks', json=payload).status_code == 422
    assert db.one('SELECT COUNT(*) n FROM tasks')['n'] == 0


def test_unavailable_auto_does_not_consume_upload_and_single_still_works(client, monkeypatch):
    config = enable_auto()
    config.asr_diarization_model = ''
    config.asr_supports_diarization = False
    payload = upload_for(register(client))
    assert client.get('/api/capabilities').json()['diarization'] is False
    assert client.post('/api/tasks', json=payload).status_code == 422
    assert db.one('SELECT confirmed FROM uploads WHERE id=?', (payload['upload_id'],))['confirmed'] == 0
    monkeypatch.setattr(main.storage, 'validate_audio', lambda *args: 40)
    payload['speakers'] = 'one'
    assert client.post('/api/tasks', json=payload).status_code == 201


def test_boundary_trailing_fragment_reassigned_to_previous_speaker():
    source = [
        {'text': '你好，今天我们复盘一下课程项目的语音转写模块，你觉得最影响体验。', 'begin_time': 0, 'end_time': 6000, 'speaker_id': 0},
        {'text': '的问题是什么？', 'begin_time': 6050, 'end_time': 6900, 'speaker_id': 1},
        {'text': '我觉得不是单纯的错别字，而是多人说话的时候分不清谁是谁。', 'begin_time': 7200, 'end_time': 13000, 'speaker_id': 1},
    ]
    result = providers.normalize_segments(source, 'auto')
    assert len(result) == 2
    assert result[0]['speaker'] == '发言人 1'
    assert result[0]['original'] == '你好，今天我们复盘一下课程项目的语音转写模块，你觉得最影响体验的问题是什么？'
    assert result[0]['end_ms'] == 6900
    assert result[1]['speaker'] == '发言人 2'


def test_restore_audio_option_runs_enhancement_before_asr(client, monkeypatch):
    enable_auto()
    user = register(client)
    payload = upload_for(user)
    payload['restore_audio'] = True
    monkeypatch.setattr(main.storage, 'validate_audio', lambda *args: 45)
    restored_calls = []
    def fake_restore(src_key, dst_key):
        restored_calls.append((src_key, dst_key))
        return 'dpdfnet'
    monkeypatch.setattr(worker.audio_restore, 'restore_oss_object', fake_restore)
    seen_keys = []
    def fake_audio_url(key, for_asr=False):
        seen_keys.append((key, for_asr))
        return f'https://audio.test/{key}'
    monkeypatch.setattr(worker.storage, 'audio_url', fake_audio_url)
    monkeypatch.setattr(main.storage, 'audio_url', fake_audio_url)

    def respond(request):
        return httpx.Response(200, json={'output': {'task_id': 'restored-job'}})
    original = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(respond)))

    res = client.post('/api/tasks', json=payload)
    assert res.status_code == 201, res.text
    task_id = res.json()['id']
    assert client.get(f'/api/tasks/{task_id}').json()['restore_audio'] is True
    asyncio.run(worker.process(db.one('SELECT * FROM tasks WHERE id=?', (task_id,))))
    assert len(restored_calls) == 1
    assert restored_calls[0][1].endswith('_restored.wav')
    assert any(k.endswith('_restored.wav') and for_asr for k, for_asr in seen_keys)
    play_url = client.get(f'/api/tasks/{task_id}/audio-url').json()['url']
    assert play_url.endswith('_restored.wav')


def test_correct_restored_segments_repairs_homophones_and_rejects_truncation(monkeypatch):
    config = enable_auto()
    config.insights_base_url = 'https://llm.test/v1'
    config.insights_model = 'qwen-plus'
    config.insights_api_key = 'test-key'

    def respond(request):
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({'segments': [
            {'position': 0, 'text': '后端这边接入了三维声纹模型，实时转写时能够对16千赫兹音频提取声纹向量。'},
            {'position': 1, 'text': '太短了'},  # Excessive truncation -> must be rejected!
        ]})}}]})

    original = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    segs = [
        {'position': 0, 'start_ms': 0, 'end_ms': 8000, 'speaker': '发言人 2', 'original': '后端这边接入了单位声纹模型，实时转锁时能够对16千赫兹音频提取声纹向量。', 'language': 'zh'},
        {'position': 1, 'start_ms': 8000, 'end_ms': 16000, 'speaker': '发言人 3', 'original': '前端结果页也配合完成了发言人分色标签和合粉条，不同角色一眼就能区分开。', 'language': 'zh'},
    ]
    repaired = asyncio.run(providers.correct_restored_segments(segs))
    assert repaired[0]['original'] == '后端这边接入了三维声纹模型，实时转写时能够对16千赫兹音频提取声纹向量。'
    assert repaired[1]['original'] == segs[1]['original']  # Truncated edit safely rejected!


def test_missing_provider_ids_do_not_invent_a_detected_person(client):
    task_id, _ = seed_task(register(client))
    db.execute("UPDATE tasks SET speakers='auto' WHERE id=?", (task_id,))
    assert client.get(f'/api/tasks/{task_id}').json()['speaker_count'] is None
