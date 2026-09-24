"""Per-track YAML storage: meta / transcription / karaoke plus media layout."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

STAGES = ("download", "extract", "separate", "transcribe", "group", "remux")

STAGE_WEIGHTS = {
    "download": (0.0, 25.0),
    "extract": (25.0, 30.0),
    "separate": (30.0, 75.0),
    "transcribe": (75.0, 95.0),
    "group": (95.0, 97.0),
    "remux": (97.0, 100.0),
}

VARIANTS = ("original", "vocals", "instrumental")


@dataclass
class Track:
    id: str
    url: str = ""
    video_id: str = ""
    title: str = ""
    duration: float | None = None
    status: str = "queued"
    stage: str = ""
    stage_progress: float = 0.0
    detail: str = ""
    error: str | None = None
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)

    def overall_progress(self) -> float:
        if self.status == "ready":
            return 100.0
        if self.stage not in STAGE_WEIGHTS:
            return 0.0
        lo, hi = STAGE_WEIGHTS[self.stage]
        return round(lo + (hi - lo) * max(0.0, min(100.0, self.stage_progress)) / 100.0, 1)


def _atomic_yaml_dump(data: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


class TrackStore:
    def __init__(self, data_dir: str | Path):
        self.root = Path(data_dir).resolve()
        self.tracks_dir = self.root / "tracks"
        self._lock = threading.RLock()

    def track_dir(self, track_id: str) -> Path:
        return self.tracks_dir / track_id

    def path(self, track_id: str, name: str) -> Path:
        return self.track_dir(track_id) / name

    def source_dir(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "source"

    def audio_dir(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "audio"

    def stems_dir(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "stems"

    def media_dir(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "media"

    def create(self, url: str, video_id: str) -> Track:
        track_id = video_id or uuid.uuid4().hex[:12]
        with self._lock:
            existing = self.get(track_id)
            if existing is not None:
                return existing
            track = Track(id=track_id, url=url, video_id=video_id)
            self.track_dir(track_id).mkdir(parents=True, exist_ok=True)
            self.save_meta(track)
            return track

    def get(self, track_id: str) -> Track | None:
        meta_path = self.path(track_id, "meta.yaml")
        if not meta_path.is_file():
            return None
        data = yaml.safe_load(meta_path.read_text(encoding="utf-8")) or {}
        known = {f for f in Track.__dataclass_fields__}
        return Track(**{k: v for k, v in data.items() if k in known})

    def save_meta(self, track: Track) -> None:
        track.updated = time.time()
        with self._lock:
            _atomic_yaml_dump(asdict(track), self.path(track.id, "meta.yaml"))

    def list(self) -> list[Track]:
        tracks: list[Track] = []
        if not self.tracks_dir.is_dir():
            return tracks
        for entry in sorted(self.tracks_dir.iterdir()):
            if entry.is_dir() and (entry / "meta.yaml").is_file():
                track = self.get(entry.name)
                if track is not None:
                    tracks.append(track)
        return sorted(tracks, key=lambda t: t.created, reverse=True)

    def update(self, track_id: str, **changes: Any) -> Track | None:
        with self._lock:
            track = self.get(track_id)
            if track is None:
                return None
            for key, value in changes.items():
                if hasattr(track, key):
                    setattr(track, key, value)
            self.save_meta(track)
            return track

    def delete(self, track_id: str) -> bool:
        with self._lock:
            track_dir = self.track_dir(track_id)
            if not track_dir.exists():
                return False
            shutil.rmtree(track_dir)
            return True

    def load_yaml(self, track_id: str, name: str) -> dict[str, Any] | None:
        path = self.path(track_id, name)
        if not path.is_file():
            return None
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    def save_yaml(self, track_id: str, name: str, data: dict[str, Any]) -> None:
        _atomic_yaml_dump(data, self.path(track_id, name))

    def media_path(self, track_id: str, variant: str) -> Path | None:
        if variant not in VARIANTS:
            return None
        path = self.media_dir(track_id) / f"{variant}.mp4"
        return path if path.is_file() else None

    def ready_variants(self, track_id: str) -> list[str]:
        return [v for v in VARIANTS if self.media_path(track_id, v) is not None]
