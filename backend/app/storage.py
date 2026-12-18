import json
import subprocess
from functools import lru_cache
import oss2
from .config import settings


@lru_cache
def bucket():
    config = settings()
    if config.oss_role_name:
        from .ecs_credentials import EcsCredentials
        auth = oss2.ProviderAuth(EcsCredentials(config.oss_role_name))
    else:
        auth = oss2.Auth(config.oss_access_key_id, config.oss_access_key_secret)
    # Public endpoint is intentional: browser uploads, provider reads and playback all need it.
    session = oss2.Session()
    session.session.trust_env = config.cloud_trust_env
    return oss2.Bucket(auth, config.oss_endpoint, config.oss_bucket, session=session, connect_timeout=15)


def upload_ticket(object_key, extension):
    content_type = {'mp3': 'audio/mpeg', 'wav': 'audio/wav', 'm4a': 'audio/mp4'}[extension]
    headers = {'Content-Type': content_type, 'x-oss-forbid-overwrite': 'true'}
    return bucket().sign_url('PUT', object_key, settings().upload_url_seconds, headers=headers), headers


def audio_url(object_key, for_asr=False):
    config = settings()
    return bucket().sign_url('GET', object_key, config.asr_audio_url_seconds if for_asr else config.audio_url_seconds)


def validate_audio(object_key, expected_size):
    head = bucket().head_object(object_key)
    if head.content_length != expected_size or not 0 < head.content_length <= settings().max_file_mb * 1024 * 1024:
        raise ValueError('音频大小与上传声明不符或超过上限，请重新上传。')
    # Probe the actual audio, never trust client-supplied duration or its filename.
    try:
        result = subprocess.run([
            settings().ffprobe_path, '-v', 'error', '-rw_timeout', '15000000', '-protocol_whitelist', 'https,tls,tcp',
            '-show_entries', 'format=duration,format_name:stream=codec_type,codec_name', '-of', 'json',
            audio_url(object_key),
        ], capture_output=True, timeout=35, check=True)
        info = json.loads(result.stdout)
        duration = float(info['format']['duration'])
        formats = set(str(info['format']['format_name']).split(','))
        streams = info['streams']
        if not isinstance(streams, list):
            raise TypeError('Invalid streams payload')
    except (subprocess.SubprocessError, KeyError, json.JSONDecodeError, FileNotFoundError, TypeError, ValueError) as exc:
        raise ValueError('无法读取音频。请确认文件完整、编码受支持，且服务器已安装 ffprobe。') from exc
    if not formats.intersection({'mp3', 'wav', 'mov', 'mp4', 'm4a'}) or not any(isinstance(stream, dict) and stream.get('codec_type') == 'audio' for stream in streams):
        raise ValueError('文件内容不是支持的 MP3、WAV 或 M4A 音频。')
    if not 0 < duration <= settings().max_duration_minutes * 60:
        raise ValueError(f'音频时长需要在 0–{settings().max_duration_minutes} 分钟之间。')
    return duration
