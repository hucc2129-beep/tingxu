import asyncio
import json
import time

import pytest

from app import db, providers, realtime
from app.config import settings
from test_application import client, register, SimulatedRealtimeProvider


def start_session(client, monkeypatch, provider, speakers='manual', mode='original'):
    register(client)
    config = settings()
    config.realtime_url = 'wss://realtime.test/stream'
    config.realtime_model = 'fixture-model'
    config.realtime_api_key = 'fixture-key'
    monkeypatch.setattr(realtime.websockets, 'connect', lambda *args, **kwargs: provider)
    response = client.post('/api/realtime/sessions', json={'speakers': speakers, 'display_mode': mode})
    assert response.status_code == 201, response.text
    return response.json()['id']


class SpeakerTurns(SimulatedRealtimeProvider):
    def __init__(self):
        super().__init__()
        self.frames = 0

    async def send(self, raw):
        value = json.loads(raw)
        self.messages.append(value)
        kind = value['type']
        if kind == 'session.update':
            await self.events.put({'type': 'session.updated'})
        elif kind == 'input_audio_buffer.append':
            self.frames += 1
            if self.frames == 1:
                await self.events.put({'type': 'input_audio_buffer.speech_started', 'item_id': 'first', 'audio_start_ms': 0})
                await self.events.put({'type': 'conversation.item.input_audio_transcription.text', 'item_id': 'first', 'text': '这句话尚未说完'})
            else:
                await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'item_id': 'first', 'transcript': '切换前开始的第一句话。'})
                await self.events.put({'type': 'input_audio_buffer.speech_started', 'item_id': 'second', 'audio_start_ms': 100})
                await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'item_id': 'second', 'transcript': '第二位发言人的话。'})
        elif kind == 'session.finish':
            await self.events.put({'type': 'conversation.item.input_audio_transcription.completed', 'item_id': 'last', 'transcript': '回到第一位发言人的最后一句。'})
            await self.events.put({'type': 'session.finished'})


def test_manual_switch_preserves_in_flight_utterance_and_saved_labels(client, monkeypatch):
    provider = SpeakerTurns()
    task_id = start_session(client, monkeypatch, provider)
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        ready = socket.receive_json()
        assert ready == {'type': 'ready', 'speaker': '发言人 1', 'speakers': 'manual'}
        socket.send_bytes(b'\x00' * 3200)
        partial = socket.receive_json()
        assert partial['type'] == 'partial' and partial['speaker'] == '发言人 1'
        socket.send_json({'type': 'speaker', 'speaker': '发言人 2'})
        assert socket.receive_json() == {'type': 'speaker', 'speaker': '发言人 2'}
        socket.send_bytes(b'\x00' * 3200)
        assert socket.receive_json()['segment']['speaker'] == '发言人 1'
        assert socket.receive_json()['segment']['speaker'] == '发言人 2'
        socket.send_json({'type': 'speaker', 'speaker': '发言人 1'})
        assert socket.receive_json()['speaker'] == '发言人 1'
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['segment']['speaker'] == '发言人 1'
        assert socket.receive_json()['status'] == 'succeeded'
    task = client.get(f'/api/tasks/{task_id}').json()
    assert task['speakers'] == 'manual' and task['speaker_count'] == 2
    assert [segment['speaker'] for segment in task['segments']] == ['发言人 1', '发言人 2', '发言人 1']
    exported = client.get(f'/api/tasks/{task_id}/export').text
    assert '发言人 1：切换前开始' in exported and '发言人 2：第二位' in exported
    assert not any(message['type'] == 'speaker' for message in provider.messages)


@pytest.mark.parametrize('speakers,name', [('one', '另一位'), ('manual', ''), ('manual', 'x' * 41), ('manual', 'invalid\nname')])
def test_invalid_speaker_control_keeps_recording_and_original_label(client, monkeypatch, speakers, name):
    task_id = start_session(client, monkeypatch, SimulatedRealtimeProvider(), speakers)
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_json({'type': 'speaker', 'speaker': name})
        response = socket.receive_json()
        assert response['type'] == 'control_error' and response['command'] == 'speaker'
        socket.send_bytes(b'\x00' * 3200)
        assert socket.receive_json()['segment']['speaker'] == '发言人 1'
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['segment']['speaker'] == '发言人 1'
        assert socket.receive_json()['status'] == 'succeeded'


def test_compatible_provider_real_identities_are_stable(client, monkeypatch):
    class IdentifiedProvider(SimulatedRealtimeProvider):
        async def send(self, raw):
            kind = json.loads(raw)['type']
            if kind == 'input_audio_buffer.append':
                for index, identity in enumerate((0, 1, 0)):
                    await self.events.put({'type': 'conversation.item.input_audio_transcription.completed',
                        'item_id': str(index), 'speaker_id': identity, 'transcript': '相同的句子。'})
            elif kind == 'session.finish':
                await self.events.put({'type': 'session.finished'})
            else:
                await super().send(raw)
    task_id = start_session(client, monkeypatch, IdentifiedProvider())
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00' * 3200)
        assert [socket.receive_json()['segment']['speaker'] for _ in range(3)] == ['发言人 1', '发言人 2', '发言人 1']
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['status'] == 'succeeded'


def test_realtime_does_not_claim_automatic_diarization_without_ready_model(client, monkeypatch):
    start_session(client, monkeypatch, SimulatedRealtimeProvider())
    settings().realtime_speaker_enabled = False
    capabilities = client.get('/api/capabilities').json()
    assert capabilities['realtime_manual_speakers'] and not capabilities['realtime_diarization']
    assert client.post('/api/realtime/sessions', json={'speakers': 'auto'}).status_code == 503
    assert realtime.speaker_identifier({'speaker_id': 0}) == '0'
    for value in (None, -1, True, '', '-1'):
        assert realtime.speaker_identifier({'speaker_id': value}) is None


def test_finish_saves_tail_without_waiting_for_slow_translation(client, monkeypatch):
    config = settings()
    config.translation_base_url = 'https://translation.test/v1'
    config.translation_model = 'fixture-text'
    config.translation_api_key = 'fixture-key'
    started = []

    async def slow_translation(text, language):
        started.append(text)
        await asyncio.Event().wait()

    monkeypatch.setattr(providers, 'translate', slow_translation)
    task_id = start_session(client, monkeypatch, SimulatedRealtimeProvider(), mode='bilingual')
    with client.websocket_connect(f'/api/realtime/sessions/{task_id}/stream', headers={'origin': 'http://testserver'}) as socket:
        assert socket.receive_json()['type'] == 'ready'
        socket.send_bytes(b'\x00' * 3200)
        assert socket.receive_json()['segment']['translation_status'] == 'pending'
        start = time.monotonic()
        socket.send_json({'type': 'finish'})
        assert socket.receive_json()['segment']['original'] == '停止时的最后一句。'
        assert socket.receive_json()['status'] == 'succeeded'
        assert time.monotonic() - start < 2
    task = client.get(f'/api/tasks/{task_id}').json()
    assert started and task['status'] == 'succeeded'
    assert len(task['segments']) == 2
    assert all(segment['translation_status'] == 'pending' for segment in task['segments'])
    assert client.get(f'/api/tasks/{task_id}/export').status_code == 200
    assert client.get(f'/api/tasks/{task_id}/export?mode=bilingual').status_code == 409
