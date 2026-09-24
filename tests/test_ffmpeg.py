import io
from pathlib import Path

import pytest

from karavoka import ffmpeg
from karavoka.ffmpeg import (
    FfmpegError,
    extract_audio,
    faststart_copy,
    ffprobe_duration,
    parse_ffmpeg_progress,
    remux_variant,
)


def test_parse_ffmpeg_progress():
    assert parse_ffmpeg_progress("out_time_us=1234000") == pytest.approx(1.234)
    assert parse_ffmpeg_progress("frame=42") is None


def test_ffprobe_duration(monkeypatch):
    class Result:
        returncode = 0
        stdout = "213.352000\n"
        stderr = ""

    monkeypatch.setattr(ffmpeg.subprocess, "run", lambda cmd, **kw: Result())
    assert ffprobe_duration(Path("x.mp4")) == pytest.approx(213.352)


def test_ffprobe_duration_error(monkeypatch):
    class Result:
        returncode = 1
        stdout = ""
        stderr = "boom"

    monkeypatch.setattr(ffmpeg.subprocess, "run", lambda cmd, **kw: Result())
    with pytest.raises(FfmpegError):
        ffprobe_duration(Path("x.mp4"))


def _patch_ffmpeg(monkeypatch, dest_root: Path):
    commands = []

    class FakeProc:
        stdout = io.StringIO("out_time_us=1000000\nout_time_us=2000000\n")
        stderr = io.StringIO("")

        def wait(self, timeout=None):
            (dest_root / "out.opus").write_bytes(b"audio")
            return 0

    def fake_popen(cmd, **kw):
        commands.append(cmd)
        return FakeProc()

    monkeypatch.setattr(ffmpeg.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ffmpeg, "ffprobe_duration", lambda path: 4.0)
    return commands


def test_extract_audio_progress_and_command(tmp_path, monkeypatch):
    source = tmp_path / "video.mp4"
    source.write_bytes(b"v")
    dest = tmp_path / "audio" / "upload.opus"
    commands = _patch_ffmpeg(monkeypatch, tmp_path)
    progress = []
    extract_audio(source, dest, progress_cb=progress.append)
    assert progress == [25.0, 50.0]
    joined = " ".join(commands[0])
    assert "-vn" in joined and "libopus" in joined and "-y" in joined


def test_remux_variant_maps_streams(tmp_path, monkeypatch):
    video = tmp_path / "video.mp4"
    audio = tmp_path / "stems.opus"
    video.write_bytes(b"v")
    audio.write_bytes(b"a")
    dest = tmp_path / "instrumental.mp4"
    commands = _patch_ffmpeg(monkeypatch, tmp_path)
    remux_variant(video, audio, dest)
    joined = " ".join(commands[0])
    assert "0:v:0" in joined and "1:a:0" in joined and "aac" in joined and "+faststart" in joined


def test_faststart_copy(tmp_path, monkeypatch):
    source = tmp_path / "video.mp4"
    source.write_bytes(b"v")
    dest = tmp_path / "original.mp4"
    commands = _patch_ffmpeg(monkeypatch, tmp_path)
    faststart_copy(source, dest)
    joined = " ".join(commands[0])
    assert "-map 0" in joined and "-c copy" in joined


def test_ffmpeg_failure_raises(monkeypatch, tmp_path):
    class FakeProc:
        stdout = io.StringIO("")
        stderr = io.StringIO("bad args")

        def wait(self, timeout=None):
            return 3

    monkeypatch.setattr(ffmpeg.subprocess, "Popen", lambda cmd, **kw: FakeProc())
    monkeypatch.setattr(ffmpeg, "ffprobe_duration", lambda path: 4.0)
    with pytest.raises(FfmpegError):
        extract_audio(tmp_path / "v.mp4", tmp_path / "o.opus")
