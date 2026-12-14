"""Configuration loading: config.yaml deep-merged over defaults, env overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8979
    backend: str = "waitress"
    log_level: str = "info"
    log_file: str | None = None


@dataclass
class PipelineConfig:
    workers: int = 1  # parallel pipeline workers; 1 = strict FIFO queue


@dataclass
class ServicesConfig:
    whisperx_url: str = "http://192.168.0.127:8001"
    demucs_url: str = "http://192.168.0.127:8002"


@dataclass
class DemucsConfig:
    backend: str = "http"  # http | openvino (in-process)
    model_dir: str = "/app/data/models/htdemucs-ov"
    device: str = "GPU"    # GPU | CPU (OpenVINO device)
    cache_dir: str | None = None


@dataclass
class BrowserFallbackConfig:
    enabled: bool = True
    harvest_cooldown_seconds: int = 300
    page_settle_seconds: int = 4


@dataclass
class YouTubeConfig:
    format: str = "bv*[ext=mp4][height<=720]+ba[ext=m4a]/b[ext=mp4]/b"
    cookies_file: str | None = None
    update_cooldown_hours: float = 24.0
    allow_pip_update: bool = True
    browser_fallback: BrowserFallbackConfig = field(default_factory=BrowserFallbackConfig)


@dataclass
class DiarizationConfig:
    hf_token_env: str = "KARAVOKA_HF_TOKEN"


@dataclass
class TranscriptionConfig:
    language: str = "auto"
    beam_size: int = 5


@dataclass
class GroupingConfig:
    max_line_chars: int = 0  # 0 = unlimited; char-based cuts disabled
    min_words: int = 3
    break_gap: float = 2.0
    wide_space: float = 1.0


@dataclass
class LlmConfig:
    enabled: bool = True
    url: str = "http://192.168.0.126:8000"
    model: str = "b"
    timeout: float = 300.0
    max_tokens: int = 16000
    temperature: float = 0.0


DEFAULT_STYLING: dict[str, Any] = {
    "font_family": "Arial, Helvetica, sans-serif",
    "font_scale": 0.075,
    "alpha": 0.9,
    "position": "bottom",
    "bottom_margin": 0.07,
    "max_rows": 2,
    "gap_threshold": 5.0,
    "resume_threshold": 3.0,
    "countdown_template": "Next lyrics in {seconds}s",
}

DEFAULT_SPEAKERS: dict[str, Any] = {
    "SPEAKER_00": {
        "name": "Vocal",
        "base_color": "#f2f2f2",
        "active_color": "#ffd54f",
        "outline_color": "#000000",
    }
}


@dataclass
class DefaultsConfig:
    styling: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_STYLING))
    speakers: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SPEAKERS))
    grouping: GroupingConfig = field(default_factory=GroupingConfig)


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    pipeline: PipelineConfig = field(default_factory=PipelineConfig)
    services: ServicesConfig = field(default_factory=ServicesConfig)
    demucs: DemucsConfig = field(default_factory=DemucsConfig)
    youtube: YouTubeConfig = field(default_factory=YouTubeConfig)
    diarization: DiarizationConfig = field(default_factory=DiarizationConfig)
    transcription: TranscriptionConfig = field(default_factory=TranscriptionConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)
    defaults: DefaultsConfig = field(default_factory=DefaultsConfig)
    data_dir: str = "data"
    source: str = "defaults"

    @property
    def hf_token(self) -> str | None:
        return os.environ.get(self.diarization.hf_token_env) or None


def _coerce(raw: str, target_type: Any) -> Any:
    origin = getattr(target_type, "__origin__", None)
    if target_type is bool or origin is bool:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    if target_type is int or origin is int:
        return int(raw)
    if target_type is float or origin is float:
        return float(raw)
    return raw


def _apply_env(obj: Any, prefix: str) -> None:
    """Map env vars onto the tree: KARAVOKA_SERVER__PORT, KARAVOKA_SERVER__LOG_LEVEL, ..."""
    if not is_dataclass(obj):
        return
    for f in fields(obj):
        value = getattr(obj, f.name)
        if is_dataclass(value):
            sep = "_" if prefix == "KARAVOKA" else "__"
            _apply_env(value, f"{prefix}{sep}{f.name.upper()}")
            continue
        raw = os.environ.get(f"{prefix}__{f.name.upper()}")
        if raw is not None:
            setattr(obj, f.name, _coerce(raw, type(value)))


def _merge(obj: Any, data: dict[str, Any]) -> None:
    for key, value in data.items():
        if not hasattr(obj, key):
            continue
        current = getattr(obj, key)
        if is_dataclass(current) and isinstance(value, dict):
            _merge(current, value)
        else:
            setattr(obj, key, value)


def load_config(path: str | Path | None = None) -> Config:
    config = Config()
    explicit = path or os.environ.get("KARAVOKA_CONFIG")
    candidates = [Path(explicit)] if explicit else [Path("config.yaml")]
    for candidate in candidates:
        if candidate.is_file():
            loaded = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                _merge(config, loaded)
            config.source = str(candidate)
            break
    config.data_dir = os.environ.get("KARAVOKA_DATA_DIR", config.data_dir)
    _apply_env(config, "KARAVOKA")
    return config
