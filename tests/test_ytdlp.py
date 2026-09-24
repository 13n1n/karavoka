import io
import time
from pathlib import Path

import pytest

from karavoka.ytdlp import (
    YtDlp,
    YtDlpError,
    extract_video_id,
    parse_progress_line,
)


def test_extract_video_id_formats():
    assert extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=42") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/live/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://example.com/nope") is None
    assert extract_video_id("") is None


def test_parse_progress_line():
    assert parse_progress_line("[download]  42.3% of    7.55MiB at  ...") == pytest.approx(42.3)
    assert parse_progress_line("[download] 100% of 7.55MiB in 00:00:03") == 100.0
    assert parse_progress_line("[info] dQw4w9WgXcQ: Downloading webpage") is None


def test_resolve_binary_prefers_data_dir(tmp_path: Path):
    from karavoka.ytdlp import resolve_binary

    local = tmp_path / "bin" / "yt-dlp"
    local.parent.mkdir(parents=True)
    local.write_text("#!/bin/sh\nexit 0\n")
    resolved = resolve_binary(tmp_path)
    assert resolved == str(local)


def test_update_needed_respects_cooldown(tmp_path: Path, monkeypatch):
    ydl = YtDlp(_config(), tmp_path)
    assert ydl.update_needed() is True
    ydl._save_state({"last_check": time_now(), "last_version": "1"})
    assert ydl.update_needed() is False


def time_now():

    return time.time()


def _config():
    from karavoka.config import Config

    return Config()


def test_update_runs_standalone_flag(tmp_path: Path, monkeypatch):
    ydl = YtDlp(_config(), tmp_path)
    calls = []

    def fake_run(args, timeout=900.0):
        calls.append(args)
        return CompletedStub(0, "Latest version: 2026.01.01, type: standalone\n", "")

    monkeypatch.setattr(ydl, "_run", fake_run)
    monkeypatch.setattr(ydl, "version", lambda: "2026.01.01")
    version = ydl.update()
    assert version == "2026.01.01"
    assert calls[0][0] == "-U"
    assert ydl._load_state()["last_version"] == "2026.01.01"


class CompletedStub:
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_update_falls_back_to_pip(tmp_path: Path, monkeypatch):
    ydl = YtDlp(_config(), tmp_path)
    stub = CompletedStub(1, "", "It appears you installed yt-dlp with pip")
    monkeypatch.setattr(ydl, "_run", lambda args, timeout=900.0: stub)
    monkeypatch.setattr(ydl, "_pip_update", lambda: "2027.0.0")
    assert ydl.update() == "2027.0.0"


def test_download_success_progress_and_info(tmp_path: Path, monkeypatch):
    ydl = YtDlp(_config(), tmp_path)
    dest = tmp_path / "src"
    dest.mkdir()
    progress = []

    class FakeProc:
        stdout = io.StringIO(
            "[youtube] dQw4w9WgXcQ: Downloading webpage\n"
            "[download]   4.2% of 7.55MiB\n"
            "[download]  55.0% of 7.55MiB\n"
            "[download] 100% of 7.55MiB\n"
        )
        stderr = io.StringIO("")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr("karavoka.ytdlp.subprocess.Popen", lambda cmd, **kw: _prepare(dest, FakeProc()))
    _fake_binary(monkeypatch)

    result = ydl.download("https://youtu.be/x", dest, progress_cb=progress.append)
    assert progress == [4.2, 55.0, 100.0]
    assert result.filepath.name == "video.mp4"
    assert result.info["title"] == "Never Gonna Give You Up"
    assert result.info["duration"] == 213


def _prepare(dest, proc):
    (dest / "video.mp4").write_bytes(b"media")
    (dest / "video.info.json").write_text('{"title": "Never Gonna Give You Up", "duration": 213, "id": "dQw4w9WgXcQ"}')
    return proc


def _fake_binary(monkeypatch):
    monkeypatch.setattr("karavoka.ytdlp.resolve_binary", lambda data_dir: "/fake/yt-dlp")


def test_download_kills_process_on_callback_cancel(tmp_path: Path, monkeypatch):
    from karavoka.pipeline import PipelineCancelled

    ydl = YtDlp(_config(), tmp_path)
    dest = tmp_path / "src"
    dest.mkdir()
    killed = []

    class FakeProc:
        stdout = io.StringIO("[download]  10.0% of 7.55MiB\n[download]  20.0% of 7.55MiB\n")
        stderr = io.StringIO("")

        def wait(self, timeout=None):
            return 0

        def kill(self):
            killed.append(True)

    monkeypatch.setattr("karavoka.ytdlp.subprocess.Popen", lambda cmd, **kw: FakeProc())
    _fake_binary(monkeypatch)

    def cancel_cb(pct: float) -> None:
        raise PipelineCancelled("stop")

    with pytest.raises(PipelineCancelled):
        ydl.download("https://youtu.be/x", dest, progress_cb=cancel_cb)
    assert killed == [True]


def test_download_failure_raises_with_output(tmp_path: Path, monkeypatch):
    ydl = YtDlp(_config(), tmp_path)
    dest = tmp_path / "src"
    dest.mkdir()

    class FakeProc:
        stdout = io.StringIO("[youtube] x: Downloading webpage\n")
        stderr = io.StringIO("ERROR: [youtube] x: Sign in to confirm you're not a bot\n")

        def wait(self, timeout=None):
            return 1

    monkeypatch.setattr("karavoka.ytdlp.subprocess.Popen", lambda cmd, **kw: FakeProc())
    _fake_binary(monkeypatch)
    with pytest.raises(YtDlpError) as excinfo:
        ydl.download("https://youtu.be/x", dest)
    assert "not a bot" in excinfo.value.output
