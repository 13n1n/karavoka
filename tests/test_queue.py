"""FIFO processing queue: enqueue instead of immediate parallel processing."""

import threading

import pytest

from karavoka.config import Config
from karavoka.pipeline import Pipeline
from karavoka.tracks import TrackStore

from .conftest import RICKROLL_ID, RICKROLL_URL


@pytest.fixture()
def pipeline(config: Config, store: TrackStore) -> Pipeline:
    return Pipeline(store, config)


def test_fifo_single_worker(store, pipeline, monkeypatch):
    order: list[str] = []
    counters = {"active": 0, "max_active": 0}
    release_first = threading.Event()
    first_started = threading.Event()

    def fake_run(track_id: str) -> None:
        counters["active"] += 1
        counters["max_active"] = max(counters["max_active"], counters["active"])
        order.append(track_id)
        if track_id == "dQw4w9WgXcQ":
            first_started.set()
            release_first.wait(timeout=10)
        counters["active"] -= 1

    monkeypatch.setattr(pipeline, "_run", fake_run)

    tracks = [store.create(f"https://youtu.be/{tid}", tid) for tid in ("dQw4w9WgXcQ", "aaa", "bbb")]
    assert all(pipeline.enqueue(t.id) for t in tracks)

    assert first_started.wait(timeout=10)
    assert order == ["dQw4w9WgXcQ"]
    assert counters["max_active"] == 1
    assert pipeline.queue_position("aaa") == 1
    assert pipeline.queue_position("bbb") == 2
    assert store.get("aaa").status == "queued"
    assert pipeline.enqueue("aaa") is False  # already queued

    release_first.set()
    assert pipeline._queue.join() is None
    deadline = threading.Event()
    deadline.wait(timeout=2.0)  # let the last finally-block settle
    assert order == ["dQw4w9WgXcQ", "aaa", "bbb"]
    assert counters["max_active"] == 1
    assert all(pipeline.queue_position(t.id) is None for t in tracks)


def test_cancelled_queued_track_is_skipped(store, pipeline, monkeypatch):
    ran: list[str] = []
    release_first = threading.Event()
    first_started = threading.Event()

    def fake_run(track_id: str) -> None:
        ran.append(track_id)
        if track_id == "dQw4w9WgXcQ":
            first_started.set()
            release_first.wait(timeout=10)

    monkeypatch.setattr(pipeline, "_run", fake_run)

    first = store.create(RICKROLL_URL, RICKROLL_ID)
    second = store.create("https://youtu.be/aaa", "aaa")
    pipeline.enqueue(first.id)
    pipeline.enqueue(second.id)
    assert first_started.wait(timeout=10)

    pipeline.cancel(second.id)
    release_first.set()
    pipeline._queue.join()
    deadline = threading.Event()
    deadline.wait(timeout=2.0)
    assert ran == ["dQw4w9WgXcQ"]
    assert pipeline.queue_position(second.id) is None


def test_recover_requeues_processing_tracks(store, pipeline, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def fake_run(track_id: str) -> None:
        started.set()
        release.wait(timeout=10)

    monkeypatch.setattr(pipeline, "_run", fake_run)
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    store.update(track.id, status="processing", stage="separate", stage_progress=40.0)

    assert pipeline.recover() == 1
    assert started.wait(timeout=10)  # worker picked the requeued track up
    fresh = store.get(track.id)
    assert fresh.status == "queued"
    assert "requeued" in (fresh.detail or "")
    release.set()


def test_remove_waits_and_deletes_queued_track(store, pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, "_run", lambda track_id: None)
    track = store.create("https://youtu.be/aaa", "aaa")
    pipeline.enqueue(track.id)
    pipeline._queue.join()
    assert pipeline.remove(track.id) is True
    assert store.get(track.id) is None
    assert pipeline.queue_position(track.id) is None
