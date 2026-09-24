"""Demucs stem-separation queue client."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

import requests

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class DemucsError(RuntimeError):
    pass


class DemucsClient:
    def __init__(self, base_url: str, timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    def _submit(self, audio_path: Path) -> dict:
        if audio_path.stat().st_size > MAX_UPLOAD_BYTES:
            raise DemucsError(f"audio too large for demucs upload: {audio_path.stat().st_size} bytes")
        with audio_path.open("rb") as fh:
            response = self.session.post(
                f"{self.base_url}/separate",
                files={"file": (audio_path.name, fh, "application/octet-stream")},
                timeout=self.timeout,
            )
        if response.status_code not in (200, 202):
            raise DemucsError(f"separate failed: HTTP {response.status_code}: {response.text[:300]}")
        task = response.json()
        if "uuid" not in task:
            raise DemucsError(f"separate response missing uuid: {response.text[:300]}")
        return task

    def _poll_once(self, uuid: str) -> dict | None:
        response = self.session.get(f"{self.base_url}/task/{uuid}", timeout=self.timeout)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def _download(self, file_url: str, dest: Path) -> None:
        response = self.session.get(f"{self.base_url}{file_url}", timeout=self.timeout, stream=True)
        if response.status_code != 200:
            raise DemucsError(f"failed to download {file_url}: HTTP {response.status_code}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as fh:
            for chunk in response.iter_content(chunk_size=1 << 16):
                fh.write(chunk)

    def separate(
        self,
        audio_path: Path,
        dest_dir: Path,
        progress_cb: Callable[[float], None] | None = None,
        poll_interval: float = 2.0,
        poll_timeout: float = 1800.0,
    ) -> dict[str, Path]:
        task = self._submit(audio_path)
        uuid = task["uuid"]
        log.info("demucs: task %s submitted (%s, %.1f MiB)", uuid, audio_path.name, audio_path.stat().st_size / 2**20)
        deadline = time.monotonic() + poll_timeout
        last_progress = 0.0
        last_milestone = -1
        while time.monotonic() < deadline:
            task = self._poll_once(uuid)
            if task is None:
                log.error("demucs: task %s vanished (404) before completion", uuid)
                raise DemucsError(f"task {uuid} vanished (404) before completion")
            status = task.get("status")
            log.debug("demucs: task %s status=%s progress=%s", uuid, status, task.get("progress"))
            if progress_cb and isinstance(task.get("progress"), (int, float)):
                last_progress = max(last_progress, float(task["progress"]))
                progress_cb(min(last_progress, 100.0))
            milestone = int(min(last_progress, 100.0)) // 10
            if status != "done" and milestone > last_milestone and last_progress > 0:
                log.info("demucs: task %s at ~%d%%", uuid, milestone * 10)
                last_milestone = milestone
            if status == "done":
                break
            if status == "failed":
                log.error("demucs: task %s failed: %s", uuid, task.get("error", "unknown error"))
                raise DemucsError(f"demucs job failed: {task.get('error', 'unknown error')}")
            time.sleep(poll_interval)
        else:
            log.error("demucs: task %s timed out after %ss", uuid, poll_timeout)
            raise DemucsError(f"demucs job {uuid} timed out after {poll_timeout}s")
        files = task.get("files") or {}
        if "vocals" not in files or "other" not in files:
            log.error("demucs: task %s finished without stem files: %s", uuid, files)
            raise DemucsError(f"demucs job {uuid} finished without stem files: {files}")
        dest_dir.mkdir(parents=True, exist_ok=True)
        stems = {
            "vocals": dest_dir / "vocals.opus",
            "instrumental": dest_dir / "other.opus",
        }
        self._download(files["vocals"], stems["vocals"])
        self._download(files["other"], stems["instrumental"])
        log.info(
            "demucs: stems downloaded — vocals %.1f MiB, other %.1f MiB",
            stems["vocals"].stat().st_size / 2**20,
            stems["instrumental"].stat().st_size / 2**20,
        )
        if progress_cb:
            progress_cb(100.0)
        return stems
