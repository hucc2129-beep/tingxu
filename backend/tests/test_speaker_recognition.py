import asyncio
import math
from pathlib import Path

import numpy as np
import pytest

from app.speaker_recognition import OnlineSpeakerRecognizer, speaker_model_ready


def test_same_voice_keeps_one_id_and_different_voice_gets_stable_new_id():
    recognizer = OnlineSpeakerRecognizer()
    assert recognizer.classify_embedding([1, 0, 0]).label == '发言人 1'
    assert recognizer.classify_embedding([.98, .02, 0]).label == '发言人 1'
    assert recognizer.classify_embedding([0, 1, 0]).label == '发言人 2'
    assert recognizer.classify_embedding([.01, .99, 0]).label == '发言人 2'
    assert recognizer.classify_embedding([1, 0, 0]).label == '发言人 1'
    assert len(recognizer.centroids) == 2


def test_ambiguous_voice_stays_unknown_without_modifying_clusters():
    recognizer = OnlineSpeakerRecognizer()
    recognizer.classify_embedding([1, 0, 0])
    recognizer.classify_embedding([0, 1, 0])
    counts = recognizer.counts.copy()
    match = recognizer.classify_embedding([1, 1, 0])
    assert match.label is None and match.reason == 'ambiguous'
    assert recognizer.counts == counts and len(recognizer.centroids) == 2


def test_borderline_embedding_does_not_fabricate_new_speaker():
    recognizer = OnlineSpeakerRecognizer()
    recognizer.classify_embedding([1, 0])
    match = recognizer.classify_embedding([.5, math.sqrt(.75)])
    assert match.label is None and match.reason == 'ambiguous'
    assert len(recognizer.centroids) == 1


def test_short_utterances_do_not_register_or_change_speakers():
    recognizer = OnlineSpeakerRecognizer()
    assert recognizer.classify_embedding([1, 0], .5).reason == 'too_short'
    assert recognizer.centroids == []
    recognizer.classify_embedding([1, 0], 2)
    match = recognizer.classify_embedding([0, 1], 1.1)
    assert match.label is None and len(recognizer.centroids) == 1


@pytest.mark.parametrize('embedding', [[], [0, 0], [float('nan'), 1], [float('inf'), 1]])
def test_invalid_embeddings_never_create_speakers(embedding):
    recognizer = OnlineSpeakerRecognizer()
    assert recognizer.classify_embedding(embedding).reason == 'invalid_embedding'
    assert recognizer.centroids == []


def test_speaker_cap_leaves_extra_unknown_instead_of_merging_arbitrarily():
    recognizer = OnlineSpeakerRecognizer(max_speakers=1)
    recognizer.classify_embedding([1, 0])
    match = recognizer.classify_embedding([0, 1])
    assert match.label is None and match.reason == 'speaker_limit'
    assert len(recognizer.centroids) == 1


def test_mismatched_embedding_dimensions_are_rejected():
    recognizer = OnlineSpeakerRecognizer()
    recognizer.classify_embedding([1, 0])
    assert recognizer.classify_embedding([1, 0, 0]).reason == 'invalid_embedding'


def tone(seconds=2, frequency=200):
    samples = np.sin(np.arange(int(seconds * 16000)) * 2 * np.pi * frequency / 16000) * .1
    return (samples * 32768).astype('<i2').tobytes()


def test_actual_pcm_is_passed_to_injected_voice_extractor_and_bounded():
    calls = []

    def extract(samples, sample_rate):
        calls.append((samples.copy(), sample_rate))
        return [1, 0, 0]

    recognizer = OnlineSpeakerRecognizer(extractor=extract)

    async def run():
        assert await recognizer.prepare()
        assert (await recognizer.classify(tone(20))).label == '发言人 1'
        assert (await recognizer.classify(tone(2))).label == '发言人 1'

    asyncio.run(run())
    assert len(calls) == 2
    assert all(sample_rate == 16000 and len(samples) <= 16000 * 8 for samples, sample_rate in calls)
    assert all(samples.dtype == np.float32 for samples, _ in calls)


@pytest.mark.parametrize('pcm,reason', [(b'\0' * 64000, 'silence'),
                                      (b'\0' * 16000, 'too_short'),
                                      (np.full(32000, 32767, dtype='<i2').tobytes(), 'noisy'),
                                      (b'1', 'invalid_audio')], ids=['silence', 'short', 'clipped', 'invalid'])
def test_insufficient_audio_never_calls_embedding_model(pcm, reason):
    def extract(*args):
        pytest.fail('Insufficient audio must remain unknown without model inference')

    recognizer = OnlineSpeakerRecognizer(extractor=extract)
    match = asyncio.run(recognizer.classify(pcm))
    assert match.label is None and match.reason == reason
    assert recognizer.centroids == []


def test_missing_model_reports_unavailable_without_invented_label(tmp_path):
    recognizer = OnlineSpeakerRecognizer(model_path=tmp_path / 'missing.onnx')
    assert not speaker_model_ready(recognizer.model_path)
    assert not asyncio.run(recognizer.prepare())
    match = asyncio.run(recognizer.classify(tone()))
    assert match.label is None and match.reason == 'unavailable'


def test_model_error_does_not_change_clusters_or_leak_error_details():
    def fail(*args):
        raise RuntimeError('private model diagnostic')

    recognizer = OnlineSpeakerRecognizer(extractor=fail)
    match = asyncio.run(recognizer.classify(tone()))
    assert match.label is None and match.reason == 'error'
    assert 'private' not in str(match) and recognizer.centroids == []
