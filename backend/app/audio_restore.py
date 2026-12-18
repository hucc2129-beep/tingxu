"""AI audio restoration pipeline for low-quality / noisy uploaded recordings.

Combines pre-leveling (dynaudnorm), neural speech enhancement via sherpa-onnx
DPDFNet (or GTCRN fallback), RMS-matched residual wet/dry blending to preserve
vocal timbre and speaker separability, and final loudness stabilization.
"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')

_application_root = Path(__file__).resolve().parents[1]
if _application_root.name == 'backend':
    _application_root = _application_root.parent

DEFAULT_DPDF_PATH = _application_root / '.models/speech-enhancement/dpdfnet_baseline.onnx'
DEFAULT_GTCRN_PATH = _application_root / '.models/speech-enhancement/gtcrn_simple.onnx'
_denoise_lock = threading.Lock()


def _ffmpeg_binary():
    from .config import settings
    configured = settings().ffprobe_path
    if configured and configured != 'ffprobe':
        candidate = Path(configured).with_name('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        if candidate.is_file():
            return str(candidate)
    found = shutil.which('ffmpeg')
    if found:
        return found
    for fallback in (r'D:\MediaToolkit\ffmpeg.exe', '/usr/bin/ffmpeg'):
        if Path(fallback).is_file():
            return fallback
    return 'ffmpeg'


def _active_model():
    if DEFAULT_DPDF_PATH.is_file() and DEFAULT_DPDF_PATH.stat().st_size > 100000:
        return 'dpdfnet', str(DEFAULT_DPDF_PATH.resolve())
    if DEFAULT_GTCRN_PATH.is_file() and DEFAULT_GTCRN_PATH.stat().st_size > 100000:
        return 'gtcrn', str(DEFAULT_GTCRN_PATH.resolve())
    return None, None


def restore_ready():
    kind, _ = _active_model()
    return (kind is not None
            and importlib.util.find_spec('sherpa_onnx') is not None
            and importlib.util.find_spec('numpy') is not None)


@lru_cache(maxsize=2)
def _denoiser(kind, model_path):
    import sherpa_onnx
    if kind == 'dpdfnet':
        model_cfg = sherpa_onnx.OfflineSpeechDenoiserModelConfig(
            dpdfnet=sherpa_onnx.OfflineSpeechDenoiserDpdfNetModelConfig(model=model_path),
            num_threads=2,
            provider='cpu',
        )
    else:
        model_cfg = sherpa_onnx.OfflineSpeechDenoiserModelConfig(
            gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=model_path),
            num_threads=2,
            provider='cpu',
        )
    return sherpa_onnx.OfflineSpeechDenoiser(sherpa_onnx.OfflineSpeechDenoiserConfig(model=model_cfg))


def restore_file(src_path, dst_path):
    """Restore a noisy local audio file into a clean 16kHz mono WAV file."""
    import numpy as np

    ffmpeg = _ffmpeg_binary()
    # Stage 1: Decode + pre-level quiet/far-field speech segments out of the noise floor.
    decoded = subprocess.run(
        [
            ffmpeg, '-y', '-i', str(src_path),
            '-ac', '1', '-ar', '16000',
            '-af', 'highpass=f=80,dynaudnorm=f=100:g=7:p=0.92:m=10',      #滤除 80Hz 以下低频底噪，动态拉齐远场/弱音片段的响度
            '-f', 'f32le', '-',
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
        check=True,
    )
    leveled = np.frombuffer(decoded.stdout, dtype=np.float32)
    if leveled.size < 1600:
        raise ValueError('音频内容过短，无法执行恢复处理。')

    # Stage 2: Neural speech enhancement + 65/35 RMS-matched residual blend.
    # Pure 100% denoising can over-suppress quiet harmonics and blur speaker identity;
    # blending 65% enhanced + 35% leveled signal recovers dropped clauses while
    # preserving distinct speaker voiceprints.
    #降噪前（leveled_cut）和 DPDFNet 降噪后（enhanced_cut），降噪结果叠加混合
    kind, model_path = _active_model()   #本地 DPDFNet降噪并保留人声
    if kind is not None and importlib.util.find_spec('sherpa_onnx') is not None:
        with _denoise_lock:
            denoiser = _denoiser(kind, model_path)
            result = denoiser(leveled, 16000)
        enhanced = np.asarray(result.samples, dtype=np.float32)
        length = min(len(leveled), len(enhanced))
        leveled_cut = leveled[:length]
        enhanced_cut = enhanced[:length]
        rms_orig = float(np.sqrt(np.mean(leveled_cut * leveled_cut)) + 1e-8)
        rms_enh = float(np.sqrt(np.mean(enhanced_cut * enhanced_cut)) + 1e-8)
        enhanced_matched = enhanced_cut * (rms_orig / rms_enh)
        wet = 0.65 if kind == 'dpdfnet' else 0.55
        out = wet * enhanced_matched + (1.0 - wet) * leveled_cut
    else:
        out = leveled

    peak = float(np.max(np.abs(out)))
    if peak > 1e-6:
        out = out / peak * 0.92
    pcm = (np.clip(out, -0.99, 0.99) * 32767.0).astype(np.int16).tobytes()

    # Stage 3: Final loudness stabilization + gentle consonant clarity into lossless 16kHz PCM WAV for ASR.
    subprocess.run(
        [
            ffmpeg, '-y', '-f', 's16le', '-ar', '16000', '-ac', '1', '-i', '-',
            '-af', 'dynaudnorm=f=120:g=9:p=0.92:m=8,treble=g=2:f=2600',
            str(dst_path),
        ],
        input=pcm,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=180,
        check=True,
    )
    return kind or 'dsp_leveling'


def restore_oss_object(source_object_key, target_object_key):
    """Download an uploaded OSS object, run AI restoration, and upload the cleaned WAV."""
    from . import storage

    with tempfile.TemporaryDirectory(prefix='tingxu-restore-') as tmp:
        src = Path(tmp) / 'input_audio'
        dst = Path(tmp) / 'restored.wav'
        storage.bucket().get_object_to_file(source_object_key, str(src))
        engine = restore_file(src, dst)
        storage.bucket().put_object_from_file(target_object_key, str(dst), headers={'Content-Type': 'audio/wav'})
        return engine
