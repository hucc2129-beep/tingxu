import asyncio
import json

from app import db, realtime, speaker_recognition
from app.config import settings
from app.speaker_recognition import SpeakerMatch
from test_application import client, register, SimulatedRealtimeProvider


class AudioTurns(SimulatedRealtimeProvider):
    def __init__(self):
        super().__init__()
        self.position = 0
        self.audio_ms = 0

    async def send(self, raw):
        event = json.loads(raw)
        if event['type'] == 'input_audio_buffer.append':
            import base64
            pcm = base64.b64decode(event['audio'])
            start, end = self.audio_ms, self.audio_ms + len(pcm) / 32
            self.audio_ms = end
            item_id = str(self.position)
            self.position += 1
            for value in (
                {'type': 'input_audio_buffer.speech_started', 'item_id': item_id, 'audio_start_ms': start},
                {'type': 'conversation.item.input_audio_transcription.text', 'item_id': item_id, 'text': '相同的话'},
                {'type': 'input_audio_buffer.speech_stopped', 'item_id': item_id, 'audio_end_ms': end},
                {'type': 'conversation.item.input_audio_transcription.completed', 'item_id': item_id, 'transcript': '相同的一句话。'},
            ):
                await self.events.put(value)
        elif event['type'] == 'session.finish':
            await self.events.put({'type': 'session.finished'})
        else:
            await super().send(raw)


def configure(client, monkeypatch, recognizer_class):
    register(client)
    config = settings()
    config.realtime_url = 'wss://fixture.test/realtime'
    config.realtime_model = 'fixture'
    config.realtime_api_key = 'fixture-key'
    config.realtime_speaker_enabled = True
    monkeypatch.setattr(speaker_recognition, 'speaker_model_ready', lambda path: True)
    monkeypatch.setattr(realtime, 'OnlineSpeakerRecognizer', recognizer_class)
    monkeypatch.setattr(realtime.websockets, 'connect', lambda *args, **kwargs: AudioTurns())


def receive_type(socket, kind):
    for _ in range(10):
        value = socket.receive_json()
        if value['type'] == kind:
            return value
    raise AssertionError(f'Expected {kind}')


def test_default_auto_uses_utterance_audio_and_persists_stable_labels(client, monkeypatch):
    seen = []

    class VoiceModel:
        def __init__(self, path):
            pass

        async def prepare(self):
            return True

        async def classify(self, pcm):
            seen.append(pcm)
            await asyncio.sleep(0)
            return SpeakerMatch('发言人 1' if pcm[0] == 1 else '发言人 2', .8, 'identified')

    configure(client, monkeypatch, VoiceModel)
    capabilities = client.get('/api/capabilities').json()
    assert capabilities['realtime_diarization']
    task_id = client.post('/api/realtime/sessions', json={}).json()['id']
    assert db.one('SELECT speakers FROM tasks WHERE id=?', (task_id,))['speakers'] == 'auto'
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        ready = socket.receive_json()
        assert ready == {'type': 'ready', 'speaker': None, 'speakers': 'auto', 'diarization': True}
        for identity, expected in ((1, '发言人 1'), (2, '发言人 2'), (1, '发言人 1')):
            pcm = bytes((identity, 0)) * 32000
            socket.send_bytes(pcm)
            partial = receive_type(socket, 'partial')
            assert partial['speaker'] is None and partial['speaker_status'] == 'pending'
            segment = receive_type(socket, 'segment')['segment']
            assert segment['speaker'] is None and segment['speaker_status'] == 'pending'
            update = receive_type(socket, 'speaker_update')['segment']
            assert update['speaker'] == expected and update['speaker_status'] == 'identified'
            assert seen[-1] == pcm
        socket.send_json({'type': 'finish'})
        assert receive_type(socket, 'done')['status'] == 'succeeded'
    detail = client.get(f'/api/tasks/{task_id}').json()
    assert detail['speaker_count'] == 2
    assert [segment['speaker'] for segment in detail['segments']] == ['发言人 1', '发言人 2', '发言人 1']
    assert all(segment['speaker_status'] == 'identified' for segment in detail['segments'])


def test_uncertain_voice_retains_words_without_fabricating_speaker(client, monkeypatch):
    class UncertainModel:
        def __init__(self, path):
            pass

        async def prepare(self):
            return True

        async def classify(self, pcm):
            return SpeakerMatch(None, None, 'too_short')

    configure(client, monkeypatch, UncertainModel)
    task_id = client.post('/api/realtime/sessions', json={}).json()['id']
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['diarization']
        socket.send_bytes(b'\x01\x00' * 8000)
        update = receive_type(socket, 'speaker_update')['segment']
        assert update['speaker'] is None and update['speaker_status'] == 'uncertain'
        assert '较短' in update['speaker_note']
        assert update['original'] == '相同的一句话。'
        socket.send_json({'type': 'finish'})
        assert receive_type(socket, 'done')['status'] == 'succeeded'
    assert client.get(f'/api/tasks/{task_id}/export').status_code == 200


def test_model_loading_failure_never_signals_ready_or_drops_saved_words(client, monkeypatch):
    class FailedModel:
        def __init__(self, path):
            pass

        async def prepare(self):
            return False

    configure(client, monkeypatch, FailedModel)
    task_id = client.post('/api/realtime/sessions', json={}).json()['id']
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        error = socket.receive_json()
        assert error['type'] == 'error' and '模型' in error['message']
        assert socket.receive_json()['status'] == 'interrupted'


def test_bounded_audio_window_uses_provider_offsets():
    window = realtime.PcmWindow(max_seconds=2)
    for value in (1, 2, 3):
        window.append(bytes((value, 0)) * 16000)
    assert len(window.data) == 64000 and window.total == 96000
    assert window.utterance(1000, 2000) == b'\x02\x00' * 16000
    assert window.utterance(2000, 3000) == b'\x03\x00' * 16000
    assert window.utterance(0, 1000) == b''


def test_default_auto_unavailable_rejects_before_reserving_task(client, monkeypatch):
    class UnusedModel:
        pass
    configure(client, monkeypatch, UnusedModel)
    monkeypatch.setattr(speaker_recognition, 'speaker_model_ready', lambda path: False)
    before = db.one('SELECT COUNT(*) n FROM tasks')['n']
    response = client.post('/api/realtime/sessions', json={})
    assert response.status_code == 503 and '声纹模型' in response.json()['detail']
    assert db.one('SELECT COUNT(*) n FROM tasks')['n'] == before


def test_text_save_from_pending_snapshot_preserves_newly_identified_speaker(client, monkeypatch):
    class UnusedModel:
        pass
    configure(client, monkeypatch, UnusedModel)
    task_id = client.post('/api/realtime/sessions', json={}).json()['id']
    db.execute("UPDATE tasks SET status='succeeded' WHERE id=?", (task_id,))
    db.execute("INSERT INTO segments(task_id,position,original,speaker,speaker_status) VALUES(?,0,'原文','发言人 2','identified')", (task_id,))
    segment_id = db.one('SELECT id FROM segments WHERE task_id=?', (task_id,))['id']
    response = client.patch(f'/api/tasks/{task_id}/segments', json={
        'revision': 0, 'title': '校对记录', 'segments': [
            {'id': segment_id, 'edited': '修改后的文字', 'speaker': None, 'speaker_status': 'pending'}]})
    assert response.status_code == 200, response.text
    segment = response.json()['segments'][0]
    assert segment['speaker'] == '发言人 2' and segment['speaker_status'] == 'identified'
    assert segment['original'] == '原文' and segment['edited'] == '修改后的文字'
