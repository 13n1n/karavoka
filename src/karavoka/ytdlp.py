"""yt-dlp subprocess wrapper: binary resolution, self-update, downloads."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

BOOTSTRAP_LOCATIONS = ("/usr/local/bin/yt-dlp-bootstrap", "/usr/bin/yt-dlp-bootstrap")
PROGRESS_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")
VIDEO_ID_RE = re.compile(r"(?:v=|/shorts/|/embed/|/live/|youtu\.be/)([0-9A-Za-z_-]{11})")


def extract_video_id(url: str) -> str | None:
    match = VIDEO_ID_RE.search(url or "")
    return match.group(1) if match else None


NOT_UPDATABLE_MARKERS = ("installed with pip", "use pip to update", "-U/--update is not supported")


class YtDlpError(RuntimeError):
    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output


@dataclass
class DownloadResult:
    filepath: Path
    info: dict


def parse_progress_line(line: str) -> float | None:
    match = PROGRESS_RE.search(line)
    return float(match.group(1)) if match else None


def resolve_binary(data_dir: Path) -> str | None:
    """Prefer a standalone, self-updatable binary on the data volume."""
    env_bin = os.environ.get("KARAVOKA_YTDLP_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    local = data_dir / "bin" / "yt-dlp"
    if local.is_file():
        local.chmod(0o755)
        return str(local)
    for bootstrap in BOOTSTRAP_LOCATIONS:
        if Path(bootstrap).is_file():
            local.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bootstrap, local)
            local.chmod(0o755)
            log.info("bootstrapped standalone yt-dlp from %s to %s", bootstrap, local)
            return str(local)
    resolved = shutil.which("yt-dlp")
    if resolved:
        log.debug("using yt-dlp from PATH: %s (pip-installed copy is not self-updatable)", resolved)
    return resolved


class YtDlp:
    def __init__(self, config, data_dir: str | Path):
        self.format = config.youtube.format
        self.update_cooldown_hours = config.youtube.update_cooldown_hours
        self.allow_pip_update = config.youtube.allow_pip_update
        self.data_dir = Path(data_dir)
        self.state_path = self.data_dir / ".ytdlp_state.yaml"

    @property
    def binary(self) -> str | None:
        return resolve_binary(self.data_dir)

    def _run(self, args: list[str], timeout: float = 900.0) -> subprocess.CompletedProcess:
        binary = self.binary
        if not binary:
            raise YtDlpError("yt-dlp binary not found")
        return subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _load_state(self) -> dict:
        if self.state_path.is_file():
            return yaml.safe_load(self.state_path.read_text(encoding="utf-8")) or {}
        return {}

    def _save_state(self, state: dict) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(yaml.safe_dump(state, sort_keys=False), encoding="utf-8")

    def update_needed(self) -> bool:
        state = self._load_state()
        last = state.get("last_check")
        return not isinstance(last, (int, float)) or (time.time() - last) > self.update_cooldown_hours * 3600

    def update(self) -> str:
        """Run self-update; returns new/current version string."""
        previous = self._load_state().get("last_version")
        result = self._run(["-U"], timeout=300)
        output = result.stdout + result.stderr
        if result.returncode != 0 or any(marker in output for marker in NOT_UPDATABLE_MARKERS):
            new_version = self._pip_update()
        else:
            new_version = self.version() or "unknown"
        self._save_state({"last_check": time.time(), "last_version": new_version})
        if new_version != previous:
            log.info("yt-dlp updated: %s -> %s", previous or "unknown", new_version)
        else:
            log.debug("yt-dlp up to date (%s)", new_version)
        return new_version

    def _pip_update(self) -> str:
        if not self.allow_pip_update:
            log.debug("pip update disabled, keeping current yt-dlp")
            return self.version() or "unknown"
        log.warning("yt-dlp not self-updatable — upgrading via pip")
        uv = shutil.which("uv")
        if uv:
            subprocess.run(
                [uv, "pip", "install", "--python", sys.executable, "-U", "yt-dlp"],
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
        return self.version() or "unknown"

    def ensure_updated(self, force: bool = False) -> None:
        if force or self.update_needed():
            log.debug("running yt-dlp update check (force=%s)", force)
            self.update()
        else:
            log.debug("skipping yt-dlp update check (cooldown)")

    def version(self) -> str | None:
        result = self._run(["--version"], timeout=60)
        return result.stdout.strip() if result.returncode == 0 else None

    def download(
        self,
        url: str,
        dest_dir: Path,
        cookies_file: Path | None = None,
        progress_cb: Callable[[float], None] | None = None,
        timeout: float = 1800.0,
    ) -> DownloadResult:
        dest_dir.mkdir(parents=True, exist_ok=True)
        args = [
            url,
            "-f",
            self.format,
            "--merge-output-format",
            "mp4",
            "-o",
            "video.%(ext)s",
            "--write-info-json",
            "--newline",
            "--no-playlist",
            "--no-part",
        ]
        if cookies_file and Path(cookies_file).is_file():
            args += ["--cookies", str(cookies_file)]
        binary = self.binary
        if not binary:
            raise YtDlpError("yt-dlp binary not found")
        log.info("downloading %s -> %s (cookies: %s)", url, dest_dir, cookies_file or "none")
        process = subprocess.Popen(
            [binary, *args],
            cwd=dest_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            for line in process.stdout or []:
                pct = parse_progress_line(line)
                if pct is not None and progress_cb:
                    progress_cb(min(pct, 100.0))
            stderr = process.stderr.read() if process.stderr else ""
            returncode = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            raise YtDlpError("yt-dlp download timed out") from None
        except BaseException:
            process.kill()
            raise
        if returncode != 0:
            log.error("yt-dlp failed (code %s): %s", returncode, stderr[-8000:])
            raise YtDlpError(f"yt-dlp exited with code {returncode}", output=stderr[-8000:])
        media = sorted(
            (p for p in dest_dir.glob("video.*") if p.suffix in {".mp4", ".webm", ".mkv", ".m4a"}),
            key=lambda p: p.stat().st_size,
            reverse=True,
        )
        info_path = dest_dir / "video.info.json"
        if not media:
            raise YtDlpError("yt-dlp finished but no media file found", output=stderr[-8000:])
        info: dict = {}
        if info_path.is_file():
            try:
                info = json.loads(info_path.read_text(encoding="utf-8"))
            except OSError, json.JSONDecodeError:
                info = {}
        log.info(
            "yt-dlp finished: %s (%.1f MiB, %.0fs) — %s",
            media[0].name,
            media[0].stat().st_size / 2**20,
            info.get("duration") or 0,
            info.get("title") or "unknown title",
        )
        return DownloadResult(filepath=media[0], info=info)
