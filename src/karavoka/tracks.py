"""Per-track YAML storage: meta / transcription / karaoke plus media layout."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

STAGES = ("download", "extract", "separate", "transcribe", "align", "group", "remux")

STAGE_WEIGHTS = {
    "download": (0.0, 25.0),
    "extract": (25.0, 30.0),
    "separate": (30.0, 70.0),
    "transcribe": (70.0, 90.0),
    "align": (90.0, 93.0),
    "group": (93.0, 96.0),
    "remux": (96.0, 100.0),
}

VARIANTS = ("original", "vocals", "instrumental")
KARAOKE_NAME = "karaoke.yaml"
DRAFT_NAME = "karaoke.edit.yaml"
BACKUP_RE = re.compile(r"^karaoke\.(\d{8}-\d{6})(?:\.\d+)?\.bak\.yaml$")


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
    llm_align: bool = False
    user_lyrics: str | None = None
    max_line_chars: int = 0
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

    def create(
        self,
        url: str,
        video_id: str,
        llm_align: bool = False,
        user_lyrics: str | None = None,
        max_line_chars: int = 0,
    ) -> Track:
        track_id = video_id or uuid.uuid4().hex[:12]
        with self._lock:
            existing = self.get(track_id)
            if existing is not None:
                return existing
            track = Track(
                id=track_id,
                url=url,
                video_id=video_id,
                llm_align=llm_align,
                user_lyrics=user_lyrics,
                max_line_chars=max(0, int(max_line_chars)),
            )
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

    def karaoke_path(self, track_id: str) -> Path:
        return self.path(track_id, KARAOKE_NAME)

    def draft_path(self, track_id: str) -> Path:
        return self.path(track_id, DRAFT_NAME)

    def _backup_name(self, track_id: str) -> Path:
        base = datetime.now().strftime("%Y%m%d-%H%M%S")
        candidate = self.path(track_id, f"karaoke.{base}.bak.yaml")
        counter = 1
        while candidate.exists():
            candidate = self.path(track_id, f"karaoke.{base}.{counter}.bak.yaml")
            counter += 1
        return candidate

    @staticmethod
    def _file_hash(path: Path) -> str:
        if not path.is_file():
            return ""
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def start_draft(self, track_id: str) -> bool:
        with self._lock:
            live = self.karaoke_path(track_id)
            if not live.is_file():
                raise FileNotFoundError(f"karaoke.yaml missing for {track_id}")
            draft = self.draft_path(track_id)
            if draft.is_file():
                return False
            shutil.copy2(live, draft)
            return True

    def discard_draft(self, track_id: str) -> bool:
        with self._lock:
            draft = self.draft_path(track_id)
            if draft.is_file():
                draft.unlink()
                return True
            return False

    def submit_draft(self, track_id: str) -> str:
        with self._lock:
            live = self.karaoke_path(track_id)
            draft = self.draft_path(track_id)
            if not live.is_file() or not draft.is_file():
                raise FileNotFoundError(f"live karaoke or draft missing for {track_id}")
            if self._file_hash(live) == self._file_hash(draft):
                draft.unlink()
                return "noop"
            backup = self._backup_name(track_id)
            os.replace(live, backup)
            os.replace(draft, live)
            return "swapped"

    def list_backups(self, track_id: str) -> list[dict[str, Any]]:
        backups: list[dict[str, Any]] = []
        track_dir = self.track_dir(track_id)
        if not track_dir.is_dir():
            return backups
        for entry in track_dir.iterdir():
            match = BACKUP_RE.match(entry.name)
            if entry.is_file() and match:
                stamp = match.group(1)
                when = datetime.strptime(stamp, "%Y%m%d-%H%M%S").timestamp()
                backups.append({"name": entry.name, "when": when, "size": entry.stat().st_size})
        return sorted(backups, key=lambda b: b["when"], reverse=True)

    def restore_backup(self, track_id: str, name: str) -> str:
        if not BACKUP_RE.match(name):
            raise ValueError(f"invalid backup name: {name}")
        with self._lock:
            live = self.karaoke_path(track_id)
            source = self.track_dir(track_id) / name
            if not source.is_file():
                raise FileNotFoundError(f"backup {name} not found")
            if self.draft_path(track_id).is_file():
                raise RuntimeError("draft exists: submit or cancel the edit first")
            if self._file_hash(live) == self._file_hash(source):
                return "noop"
            backup = self._backup_name(track_id)
            if live.is_file():
                os.replace(live, backup)
            shutil.copy2(source, live)
            return "restored"
