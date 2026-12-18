"""CPU voice embeddings and session-local online speaker clustering.

Only actual 16 kHz mono PCM is accepted. Transcript words never enter this
module. Inconclusive utterances remain unassigned instead of inventing turns.
"""
import asyncio
import importlib.util
import math
import os
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from weakref import WeakKeyDictionary

# Apply before NumPy/Sherpa imports: unbounded BLAS worker stacks consume
# hundreds of MB on many-core machines despite single-thread ONNX inference.
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')


_application_root = Path(__file__).resolve().parents[1]
if _application_root.name == 'backend':
    _application_root = _application_root.parent
DEFAULT_MODEL_PATH = _application_root / '.models/speaker-recognition/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx'
_inference_lock = threading.Lock()
_inference_slots = WeakKeyDictionary()


@dataclass(frozen=True)
class SpeakerMatch:
    label: str | None
    confidence: float | None
    reason: str


def speaker_model_ready(model_path=None):
    path = Path(model_path or DEFAULT_MODEL_PATH)
    return (path.is_file() and path.stat().st_size > 1000000
            and importlib.util.find_spec('sherpa_onnx') is not None
            and importlib.util.find_spec('numpy') is not None)


@lru_cache(maxsize=1)
def _extractor(model_path):
    import sherpa_onnx
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=model_path, num_threads=1, debug=False, provider='cpu')
    if not config.validate():
        raise ValueError('Invalid speaker embedding model')
    return sherpa_onnx.SpeakerEmbeddingExtractor(config)


def _normalized(vector):
    values = tuple(float(value) for value in vector)
    if not values or not all(math.isfinite(value) for value in values):
        return None
    norm = math.sqrt(sum(value * value for value in values))
    return tuple(value / norm for value in values) if norm > 1e-9 else None


class OnlineSpeakerRecognizer:
    def __init__(self, model_path=None, *, extractor=None, match_threshold=.60,
                 new_threshold=.42, ambiguity_margin=.08, max_speakers=6,
                 min_seconds=1.0, min_new_seconds=1.5):
        # match_threshold匹配已有发言人的最低相似度 new_threshold创建新发言人的相似度界限
        #ambiguity_margin第一候选与第二候选的最小差值   新增后续发言人至少约1.5秒
        if not -1 < new_threshold < match_threshold < 1:
            raise ValueError('Speaker thresholds must be ordered')
        if not 1 <= max_speakers <= 12:
            raise ValueError('Speaker limit must be 1–12')
        self.model_path = str(Path(model_path or DEFAULT_MODEL_PATH).resolve())
        self.extract = extractor
        self.match_threshold = match_threshold
        self.new_threshold = new_threshold
        self.ambiguity_margin = ambiguity_margin
        self.max_speakers = max_speakers
        self.min_seconds = min_seconds
        self.min_new_seconds = min_new_seconds
        self.centroids = []
        self.counts = []
        self._session_lock = asyncio.Lock()

    async def prepare(self):
        if self.extract is not None:
            return True
        if not speaker_model_ready(self.model_path):
            return False
        try:
            await asyncio.to_thread(self._prepare)
            return True
        except Exception:
            return False

    def _prepare(self):
        import numpy  # Load numeric runtime before the live session becomes ready.
        with _inference_lock:
            _extractor(self.model_path)

    def classify_embedding(self, embedding, duration_seconds=3.0):
        """Pure clustering entry point, also used by deterministic tests."""
        if duration_seconds < self.min_seconds:
            return SpeakerMatch(None, None, 'too_short')
        vector = _normalized(embedding)
        if vector is None:
            return SpeakerMatch(None, None, 'invalid_embedding')
        if self.centroids and len(vector) != len(self.centroids[0]):
            return SpeakerMatch(None, None, 'invalid_embedding')
        if not self.centroids:
            self.centroids.append(vector); self.counts.append(1)
            return SpeakerMatch('发言人 1', None, 'identified')
        #声纹向量vector和每个人声纹中心  best是最像的发言人索引，score是最高相似度，runner_up是第二高相似度 ,相似度是求余弦相似度
        scores = [sum(a * b for a, b in zip(vector, centroid)) for centroid in self.centroids]
        ranked = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
        best, score = ranked[0], scores[ranked[0]]
        runner_up = scores[ranked[1]] if len(ranked) > 1 else -1
        #沿用已有编号，需要同时满足两个条件
        if score >= self.match_threshold and score - runner_up >= self.ambiguity_margin:
            weight = min(self.counts[best], 8)
            self.centroids[best] = _normalized(a * weight + b for a, b in zip(self.centroids[best], vector))
            self.counts[best] += 1
            return SpeakerMatch(f'发言人 {best + 1}', max(-1.0, min(1.0, score)), 'identified')
        #新建编号，需要当前声音与所有已有发言人都不太相似。当前语句的有效音频时长duration_seconds
        if score < self.new_threshold and duration_seconds >= self.min_new_seconds:
            if len(self.centroids) >= self.max_speakers:
                return SpeakerMatch(None, score, 'speaker_limit')
            self.centroids.append(vector); self.counts.append(1)
            return SpeakerMatch(f'发言人 {len(self.centroids)}', None, 'identified')
        return SpeakerMatch(None, score, 'ambiguous')      #暂未区分

    def _embedding(self, pcm):
        import numpy as np
        samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
        # The model sees a bounded utterance, never an entire recording.
        samples = samples[-16000 * 8:]
        frame_count = len(samples) // 160
        if frame_count < 1:
            return None, 0.0, 'too_short'
        frames = samples[:frame_count * 160].reshape(frame_count, 160)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        voiced = np.flatnonzero(rms >= .004)
        voiced_seconds = len(voiced) * .01
        if voiced_seconds < .6:
            return None, voiced_seconds, 'silence'
        if np.mean(np.abs(samples) >= .99) > .03:
            return None, voiced_seconds, 'noisy'
        start, end = max(0, int(voiced[0]) * 160 - 1600), min(len(samples), (int(voiced[-1]) + 1) * 160 + 1600)
        samples = np.ascontiguousarray(samples[start:end])
        duration = len(samples) / 16000
        if duration < self.min_seconds:
            return None, duration, 'too_short'
        if self.extract is not None:
            return self.extract(samples, 16000), duration, None
        with _inference_lock:
            model = _extractor(self.model_path)
            stream = model.create_stream()
            stream.accept_waveform(sample_rate=16000, waveform=samples)
            stream.input_finished()
            if not model.is_ready(stream):
                return None, duration, 'too_short'
            return model.compute(stream), duration, None

    async def classify(self, pcm16_bytes):
        if not isinstance(pcm16_bytes, bytes) or len(pcm16_bytes) % 2:
            return SpeakerMatch(None, None, 'invalid_audio')
        if len(pcm16_bytes) < self.min_seconds * 32000:
            return SpeakerMatch(None, None, 'too_short')
        if self.extract is None and not speaker_model_ready(self.model_path):
            return SpeakerMatch(None, None, 'unavailable')
        loop = asyncio.get_running_loop()
        slots = _inference_slots.setdefault(loop, asyncio.Semaphore(2))
        async with self._session_lock, slots:
            try:
                embedding, duration, reason = await asyncio.to_thread(self._embedding, pcm16_bytes[-16000 * 8 * 2:])
                return SpeakerMatch(None, None, reason) if reason else self.classify_embedding(embedding, duration)
            except Exception:
                return SpeakerMatch(None, None, 'error')
