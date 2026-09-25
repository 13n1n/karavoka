import json
import threading
import time
from pathlib import Path

import pytest

from karavoka import ffmpeg as real_ffmpeg
from karavoka.config import Config
from karavoka.cookies import CookieJar
from karavoka.pipeline import Pipeline
from karavoka.tracks import TrackStore
from karavoka.ytdlp import DownloadResult, YtDlpError

from .conftest import RICKROLL_ID, RICKROLL_URL

RICKROLL_WORDS = ["never", "gonna", "give", "you", "up", "never", "gonna", "let", "you", "down"]

TRANSCRIPTION = {
    "language": "en",
    "text": "never gonna give you up never gonna let you down",
    "segments": [
        {
            "start": 0.5,
            "end": 4.0,
            "text": "never gonna give you up never gonna let you down",
            "words": [
                {"word": word, "start": 0.5 + i * 0.4, "end": 0.75 + i * 0.4} for i, word in enumerate(RICKROLL_WORDS)
            ],
        }
    ],
}


BOT_CHECK_ERROR = YtDlpError("download failed", output="Sign in to confirm you're not a bot")


class FakeYtDlp:
    def __init__(self, fail_times: int = 0, error: YtDlpError = BOT_CHECK_ERROR):
        self.fail_times = fail_times
        self.error = error
        self.attempts = 0
        self.cookies_used = []

    def ensure_updated(self, force=False):
        pass

    def download(self, url, dest_dir, cookies_file=None, progress_cb=None, timeout=1800.0):
        self.attempts += 1
        if self.cookies_used is not None and cookies_file is not None:
            self.cookies_used.append(Path(cookies_file).name)
        if self.attempts <= self.fail_times:
            raise self.error
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "video.mp4").write_bytes(b"video")
        info = {"title": "Rick Astley - Never Gonna Give You Up", "duration": 213.0, "id": RICKROLL_ID}
        (dest_dir / "video.info.json").write_text(json.dumps(info))
        if progress_cb:
            progress_cb(50.0)
            progress_cb(100.0)
        return DownloadResult(filepath=dest_dir / "video.mp4", info=info)


class FakeDemucs:
    def __init__(self):
        self.calls = 0

    def separate(self, audio_path, dest_dir, progress_cb=None, poll_interval=2.0, poll_timeout=1800.0):
        self.calls += 1
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "vocals.opus").write_bytes(b"vocals")
        (dest_dir / "other.opus").write_bytes(b"other")
        if progress_cb:
            progress_cb(0.0)
            progress_cb(100.0)
        return {"vocals": dest_dir / "vocals.opus", "instrumental": dest_dir / "other.opus"}


class SlowDemucs(FakeDemucs):
    """Blocks in the progress loop until the pipeline raises cancellation."""

    def separate(self, audio_path, dest_dir, progress_cb=None, poll_interval=2.0, poll_timeout=1800.0):
        self.calls += 1
        for pct in range(0, 101):
            if progress_cb:
                progress_cb(float(pct))
            time.sleep(0.005)
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "vocals.opus").write_bytes(b"vocals")
        (dest_dir / "other.opus").write_bytes(b"other")
        return {"vocals": dest_dir / "vocals.opus", "instrumental": dest_dir / "other.opus"}


class FakeWhisperX:
    def __init__(self, payload=None, error=None):
        self.payload = payload or TRANSCRIPTION
        self.error = error
        self.calls = 0

    def transcribe(self, audio_path, language="auto", beam_size=5, progress_cb=None):
        self.calls += 1
        if self.error:
            raise self.error
        if progress_cb:
            progress_cb(100.0)
        return self.payload


class FakeLLM:
    def __init__(self, response=None, error=None):
        self.response = response or json.dumps(
            {"lines": [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9]], "drops": [], "corrections": {}}
        )
        self.error = error
        self.calls = 0

    def chat(self, system, user):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response


@pytest.fixture()
def patched_ffmpeg(monkeypatch):
    def fake_extract(source, dest, progress_cb=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"opus")
        if progress_cb:
            progress_cb(100.0)
        return dest

    def fake_faststart(source, dest, progress_cb=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mp4-original")
        return dest

    def fake_remux(video, audio, dest, progress_cb=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(f"mp4-{dest.stem}".encode())
        return dest

    monkeypatch.setattr(real_ffmpeg, "extract_audio", fake_extract)
    monkeypatch.setattr(real_ffmpeg, "faststart_copy", fake_faststart)
    monkeypatch.setattr(real_ffmpeg, "remux_variant", fake_remux)
    return real_ffmpeg


@pytest.fixture()
def pipeline(config: Config, store: TrackStore, patched_ffmpeg) -> Pipeline:
    pipe = Pipeline(store, config)
    pipe.ytdlp = FakeYtDlp()
    pipe.demucs = FakeDemucs()
    pipe.whisperx = FakeWhisperX()
    return pipe


def make_track(store: TrackStore):
    return store.create(RICKROLL_URL, RICKROLL_ID)


def test_pipeline_happy_path(store, pipeline, caplog):
    import logging

    track = make_track(store)
    with caplog.at_level(logging.INFO, logger="karavoka.pipeline"):
        pipeline._run(track.id)
    assert "stage download" in caplog.text
    assert "stage transcribe" in caplog.text
    assert "transcribed —" in caplog.text
    assert "grouped into" in caplog.text
    assert f"track {track.id}: READY" in caplog.text
    meta = store.get(track.id)
    assert meta.status == "ready"
    assert meta.stage == "done"
    assert meta.overall_progress() == 100.0
    assert meta.title.startswith("Rick Astley")
    assert meta.duration == 213.0
    karaoke = store.load_yaml(track.id, "karaoke.yaml")
    assert karaoke["language"] == "en"
    assert karaoke["lines"]
    assert karaoke["speakers"]["SPEAKER_00"]["base_color"]
    assert store.ready_variants(track.id) == ["original", "vocals", "instrumental"]
    assert (store.media_dir(track.id) / "instrumental.mp4").read_bytes() == b"mp4-instrumental"
    transcription = store.load_yaml(track.id, "transcription.yaml")
    assert transcription["segments"][0]["words"][0]["word"] == "never"


def test_pipeline_is_resumable(store, pipeline):
    track = make_track(store)
    pipeline._run(track.id)
    pipeline.demucs.calls = 0
    pipeline.whisperx.calls = 0
    pipeline.ytdlp.attempts = 0
    pipeline._run(track.id)
    assert pipeline.demucs.calls == 0
    assert pipeline.whisperx.calls == 0
    assert pipeline.ytdlp.attempts == 0
    assert store.get(track.id).status == "ready"


def test_pipeline_marks_failure(store, pipeline, caplog):
    import logging

    pipeline.whisperx = FakeWhisperX(error=RuntimeError("whisperx exploded"))
    track = make_track(store)
    with caplog.at_level(logging.INFO, logger="karavoka.pipeline"):
        pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta.status == "failed"
    assert "whisperx exploded" in meta.error
    assert f"track {track.id}: FAILED" in caplog.text


def test_pipeline_recovers_stuck_tracks(store, pipeline):
    track = make_track(store)
    store.update(track.id, status="processing", stage="download", stage_progress=10.0)
    pipeline._run(track.id)
    assert store.get(track.id).status == "ready"


def test_bot_check_triggers_cookie_harvest(store, pipeline, monkeypatch, tmp_path):
    pipeline.ytdlp = FakeYtDlp(fail_times=2)
    track = make_track(store)
    harvested = []

    def fake_harvest(url, settle_seconds=4, headless=True):
        harvested.append({"url": url, "headless": headless})
        return [{"domain": ".youtube.com", "name": "SID", "value": "tok", "path": "/", "secure": True}]

    monkeypatch.setattr("karavoka.pipeline.browser.harvest_cookies", fake_harvest)
    monkeypatch.setattr("karavoka.pipeline.browser.ensure_display", lambda: ":99")
    pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta.status == "ready"
    assert len(harvested) == 1
    assert harvested[0]["url"] == RICKROLL_URL
    jar = CookieJar(Path(pipeline.config.data_dir))
    assert jar.exists()
    assert jar.cookies_file.read_text(encoding="utf-8").splitlines()[2].endswith("SID\ttok")
    assert pipeline.ytdlp.attempts == 3


def test_bot_check_without_fallback_fails_cleanly(store, pipeline):
    pipeline.config.youtube.browser_fallback.enabled = False
    pipeline.ytdlp = FakeYtDlp(fail_times=2)
    track = make_track(store)
    pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta.status == "failed"
    assert "bot check" in meta.error


def test_non_bot_error_surfaces_kind(store, pipeline):
    pipeline.ytdlp = FakeYtDlp(fail_times=5, error=YtDlpError("gone", output="ERROR: Video unavailable"))
    track = make_track(store)
    pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta.status == "failed"
    assert "unavailable" in meta.error


def test_regroup_respects_params_and_keeps_styling(store, pipeline):
    track = make_track(store)
    pipeline._run(track.id)
    karaoke = pipeline.regroup(track.id, {"max_line_chars": 10})
    assert len(karaoke["lines"]) > 1
    disk = store.load_yaml(track.id, "karaoke.yaml")
    assert disk["grouping"]["max_line_chars"] == 10
    assert disk["styling"]["alpha"] == karaoke["styling"]["alpha"]


def test_llm_align_stage_writes_llm_lines(store, pipeline):
    pipeline.llm = FakeLLM()
    track = store.create(RICKROLL_URL, RICKROLL_ID, llm_align=True)
    pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta.status == "ready", meta.error
    karaoke = store.load_yaml(track.id, "karaoke.yaml")
    assert karaoke["grouping"]["source"] == "llm"
    assert len(karaoke["lines"]) == 2
    assert karaoke["lines"][0]["words"][0]["w"] == "never"
    assert pipeline.llm.calls == 1


def test_llm_align_failure_falls_back_to_heuristic(store, pipeline, caplog):
    import logging

    pipeline.llm = FakeLLM(error=RuntimeError("qwen asleep"))
    track = store.create(RICKROLL_URL, RICKROLL_ID, llm_align=True)
    with caplog.at_level(logging.WARNING, logger="karavoka.pipeline"):
        pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta.status == "ready", meta.error
    karaoke = store.load_yaml(track.id, "karaoke.yaml")
    assert karaoke["grouping"]["source"] == "heuristic"
    assert karaoke["lines"]
    assert "heuristic grouping will be used" in caplog.text


def test_llm_align_skipped_when_disabled(store, pipeline):
    pipeline.llm = FakeLLM()
    track = make_track(store)
    pipeline._run(track.id)
    assert pipeline.llm.calls == 0
    karaoke = store.load_yaml(track.id, "karaoke.yaml")
    assert karaoke["grouping"]["source"] == "heuristic"


def test_align_draft_uses_llm_and_preserves_manual_fixes(store, pipeline):
    pipeline.llm = FakeLLM()
    track = make_track(store)
    pipeline._run(track.id)
    live = store.load_yaml(track.id, "karaoke.yaml")
    live["lines"][0]["words"][0]["w"] = "NEVER"
    store.save_yaml(track.id, "karaoke.edit.yaml", live)
    draft = pipeline.align_draft(track.id)
    assert draft["grouping"]["source"] == "llm"
    words_flat = [word for line in draft["lines"] for word in line["words"]]
    assert words_flat[0]["w"] == "NEVER"
    assert words_flat[0]["start"] == live["lines"][0]["words"][0]["start"]


def test_progress_detail_updates(store, pipeline):
    track = make_track(store)
    pipeline._progress(track.id, "separate", 40.0, "separating stems 40%")
    meta = store.get(track.id)
    assert meta.status == "processing"
    assert meta.stage == "separate"
    assert meta.detail.startswith("separating")


def test_remove_stops_processing_thread_and_deletes_files(store, pipeline):
    pipeline.demucs = SlowDemucs()
    track = make_track(store)
    assert pipeline.enqueue(track.id) is True
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and pipeline.store.get(track.id).stage != "separate":
        time.sleep(0.01)
    assert pipeline.remove(track.id) is True
    assert not store.track_dir(track.id).exists()
    assert store.get(track.id) is None
    deadline2 = time.monotonic() + 2.0
    while time.monotonic() < deadline2 and track.id in pipeline._running:
        time.sleep(0.01)
    assert track.id not in pipeline._running
    assert pipeline.remove(track.id) is False


def test_run_aborts_immediately_when_cancelled(store, pipeline, caplog):
    import logging

    track = make_track(store)
    pipeline._cancel_events[track.id] = threading.Event()
    pipeline._cancel_events[track.id].set()
    with caplog.at_level(logging.INFO, logger="karavoka.pipeline"):
        pipeline._run(track.id)
    assert f"track {track.id}: cancelled" in caplog.text
    assert pipeline.whisperx.calls == 0
    meta = store.get(track.id)
    assert meta.status == "queued"


def test_vanished_track_treated_as_cancelled(store, pipeline):
    track = make_track(store)
    store.delete(track.id)
    pipeline._run(track.id)
    assert pipeline.whisperx.calls == 0
    assert store.get(track.id) is None
