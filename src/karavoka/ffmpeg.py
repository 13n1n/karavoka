"""ffmpeg/ffprobe subprocess helpers with progress parsing."""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

TIME_US_RE = re.compile(r"out_time_us=(\d+)")


class FfmpegError(RuntimeError):
    pass


def parse_ffmpeg_progress(line: str) -> float | None:
    match = TIME_US_RE.match(line.strip())
    return float(match.group(1)) / 1_000_000 if match else None


def _run_with_progress(
    args: list[str],
    duration: float | None,
    progress_cb: Callable[[float], None] | None,
    timeout: float = 1800.0,
) -> None:
    log.debug("ffmpeg %s", " ".join(args))
    process = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-progress", "pipe:1", "-nostats", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for line in process.stdout or []:
            seconds = parse_ffmpeg_progress(line)
            if seconds is not None and progress_cb and duration and duration > 0:
                progress_cb(min(seconds / duration * 100.0, 100.0))
        stderr = process.stderr.read() if process.stderr else ""
        returncode = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        raise FfmpegError("ffmpeg timed out") from None
    except BaseException:
        process.kill()
        raise
    if returncode != 0:
        raise FfmpegError(f"ffmpeg exited with code {returncode}: {stderr[-2000:]}")


def ffprobe_duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise FfmpegError(f"ffprobe failed: {result.stderr.strip()}")
    try:
        return float(result.stdout.strip())
    except ValueError:
        raise FfmpegError(f"unparseable duration for {path}") from None


def extract_audio(source: Path, dest: Path, progress_cb: Callable[[float], None] | None = None) -> Path:
    duration = ffprobe_duration(source)
    log.info("ffmpeg: extracting audio from %s (%.0fs)", source.name, duration)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run_with_progress(
        ["-i", str(source), "-vn", "-c:a", "libopus", "-b:a", "128k", "-y", str(dest)],
        duration,
        progress_cb,
    )
    return dest


def faststart_copy(source: Path, dest: Path, progress_cb: Callable[[float], None] | None = None) -> Path:
    duration = ffprobe_duration(source)
    log.info("ffmpeg: faststart copy %s -> %s", source.name, dest.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run_with_progress(
        ["-i", str(source), "-map", "0", "-c", "copy", "-movflags", "+faststart", "-y", str(dest)],
        duration,
        progress_cb,
    )
    return dest


def remux_variant(
    video: Path,
    audio: Path,
    dest: Path,
    progress_cb: Callable[[float], None] | None = None,
) -> Path:
    duration = ffprobe_duration(video)
    log.info("ffmpeg: remuxing %s + %s -> %s", video.name, audio.name, dest.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run_with_progress(
        [
            "-i",
            str(video),
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-shortest",
            "-y",
            str(dest),
        ],
        duration,
        progress_cb,
    )
    return dest
