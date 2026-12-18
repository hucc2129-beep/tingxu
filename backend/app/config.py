from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parents[2] / '.env', env_file_encoding='utf-8', extra='ignore')
    app_env: Literal['development', 'ip-demo', 'production'] = 'development'
    public_origin: str = 'http://localhost:5173'
    database_path: str = 'data/tingxu.db'
    cookie_secure: bool = False
    session_days: int = 7
    cloud_trust_env: bool = True
    ffprobe_path: str = 'ffprobe'
    asr_model_name: str = 'Qwen-Audio-3.1-ASR-Flash'
    asr_base_url: str = ''
    asr_model: str = ''
    asr_api_key: str = ''
    asr_protocol: str = 'openai_audio_chat'
    asr_supports_diarization: bool = False
    asr_diarization_model: str = ''
    asr_supports_timestamps: bool = False
    asr_timeout_seconds: int = 300
    task_timeout_seconds: int = 7200
    task_concurrency: int = 2
    realtime_url: str = ''
    realtime_model: str = ''
    realtime_api_key: str = ''
    realtime_max_minutes: int = 30
    realtime_max_connections: int = 2
    realtime_speaker_enabled: bool = True
    realtime_speaker_model_path: str = '.models/speaker-recognition/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx'
    translation_base_url: str = ''
    translation_model: str = ''
    translation_api_key: str = ''
    translation_concurrency: int = 2
    insights_base_url: str = ''
    insights_model: str = ''
    insights_api_key: str = ''
    insights_min_seconds: int = 30
    insights_min_text_units: int = 120
    oss_region: str = 'cn-hangzhou'
    oss_bucket: str = 'tingxu-audio-23312'
    oss_endpoint: str = 'https://oss-cn-hangzhou.aliyuncs.com'
    oss_internal_endpoint: str = ''
    oss_access_key_id: str = ''
    oss_access_key_secret: str = ''
    oss_role_name: str = ''
    upload_url_seconds: int = 900
    audio_url_seconds: int = 3600
    asr_audio_url_seconds: int = 10800
    max_file_mb: int = 100
    max_duration_minutes: int = 20
    daily_audio_minutes: int = 180
    max_pending_tasks: int = 4
    daily_task_limit: int = 30

    @model_validator(mode='after')
    def validate_production(self):
        if self.app_env == 'production':
            if not self.public_origin.startswith('https://') or not self.cookie_secure:
                raise ValueError('Production requires HTTPS PUBLIC_ORIGIN and COOKIE_SECURE=true')
        parsed = urlparse(self.public_origin)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.path not in ('', '/') or parsed.query or parsed.fragment or parsed.username:
            raise ValueError('PUBLIC_ORIGIN must contain only a valid HTTP(S) origin, without a path')
        if self.asr_protocol not in ('openai_audio_chat', 'dashscope_file', 'dashscope_multimodal'):
            raise ValueError('Unsupported ASR_PROTOCOL')
        if not 1 <= self.task_concurrency <= 4:
            raise ValueError('TASK_CONCURRENCY must be 1–4')
        if not 1 <= self.translation_concurrency <= 4:
            raise ValueError('TRANSLATION_CONCURRENCY must be 1–4')
        if not 1 <= self.realtime_max_connections <= 10 or not 1 <= self.realtime_max_minutes <= 60:
            raise ValueError('Realtime caps must be 1–10 connections and 1–60 minutes')
        if self.max_file_mb < 1 or self.max_duration_minutes < 1 or self.daily_task_limit < 1 or self.daily_audio_minutes < 1:
            raise ValueError('File, duration and daily limits must be positive')
        if self.insights_min_seconds < 1 or self.insights_min_text_units < 1:
            raise ValueError('Insights minimum duration and text length must be positive')
        if self.asr_audio_url_seconds < self.task_timeout_seconds + 300:
            raise ValueError('ASR_AUDIO_URL_SECONDS must cover TASK_TIMEOUT_SECONDS plus 300 seconds')
        if self.asr_protocol == 'dashscope_multimodal' and self.max_duration_minutes > 5:
            raise ValueError('Qwen-Audio-ASR synchronous recognition supports at most 5 minutes per file')
        return self

    @property
    def allowed_origins(self):
        origins = {self.public_origin.rstrip('/')}
        if self.app_env == 'development':
            origins.update({'http://localhost:5173', 'http://127.0.0.1:5173', 'http://testserver'})
        elif self.app_env == 'ip-demo':
            # Allows a secure-context localhost browser through an SSH tunnel.
            origins.update({'http://127.0.0.1:8080', 'http://localhost:8080'})
        return origins

    @property
    def storage_ready(self):
        return bool((self.oss_access_key_id and self.oss_access_key_secret) or self.oss_role_name)

    @property
    def upload_ready(self):
        return self.storage_ready and bool(self.asr_base_url and self.asr_model and self.asr_api_key)

    @property
    def realtime_ready(self):
        return bool(self.realtime_url and self.realtime_model and self.realtime_api_key)

    @property
    def speaker_model_path(self):
        path = Path(self.realtime_speaker_model_path)
        root = Path(__file__).resolve().parents[1]
        if root.name == 'backend':
            root = root.parent
        return path if path.is_absolute() else root / path

    @property
    def realtime_diarization_ready(self):
        from .speaker_recognition import speaker_model_ready
        return self.realtime_ready and self.realtime_speaker_enabled and speaker_model_ready(self.speaker_model_path)

    @property
    def diarization_ready(self):
        return self.upload_ready and self.asr_protocol == 'dashscope_file' and bool(self.asr_diarization_model or self.asr_supports_diarization)

    @property
    def translation_ready(self):
        return self.translation_provider is not None

    @property
    def translation_provider(self):
        explicit = (self.translation_base_url, self.translation_model, self.translation_api_key)
        # An incomplete override must not silently mix providers or credentials.
        if any(explicit):
            return explicit if all(explicit) else None
        if self.insights_ready:
            return (self.insights_base_url, self.insights_model, self.insights_api_key)
        return None

    @property
    def insights_ready(self):
        return bool(self.insights_base_url and self.insights_model and self.insights_api_key)


@lru_cache
def settings():
    return Settings()
