"""Full rick-roll pipeline against real YouTube + LAN services (API.md).

First run downloads and processes https://www.youtube.com/watch?v=dQw4w9WgXcQ
and takes minutes (CPU-bound stages run remotely); artifacts are cached in
<repo>/data so subsequent runs resume instantly. Nothing is ever played
(the test is headless — "muted" by construction).

Skips when the LAN services or YouTube are unreachable.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import requests

from karavoka.config import Config
from karavoka.pipeline import Pipeline
from karavoka.tracks import TrackStore

from .conftest import RICKROLL_ID, RICKROLL_URL

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"


def _reachable(url: str) -> bool:
    try:
        return requests.get(f"{url}/health", timeout=3).ok
    except requests.RequestException:
        return False


@pytest.fixture(scope="module")
def pipeline() -> Pipeline:
    config = Config()
    config.data_dir = str(DATA_DIR)
    store = TrackStore(DATA_DIR)
    return Pipeline(store, config)


def test_rickroll_end_to_end(pipeline: Pipeline):
    config = pipeline.config
    if not (_reachable(config.services.whisperx_url) and _reachable(config.services.demucs_url)):
        pytest.skip("LAN whisperx/demucs services unreachable")
    store = pipeline.store
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    pipeline._run(track.id)
    meta = store.get(track.id)
    assert meta is not None
    if meta.status == "failed" and meta.error and "bot" in meta.error.lower():
        pytest.skip(f"youtube bot check blocked download: {meta.error[:200]}")
    assert meta.status == "ready", f"pipeline failed: {meta.error}"
    assert meta.title
    assert meta.duration and meta.duration > 120
    karaoke = store.load_yaml(track.id, "karaoke.yaml")
    assert karaoke is not None
    lines = karaoke["lines"]
    assert len(lines) > 10
    words = [word for line in lines for word in line["words"]]
    assert len(words) > 50
    for word in words:
        assert word["end"] >= word["start"]
    joined = " ".join(word["w"] for word in words).lower()
    assert "never" in joined and "give you up" in joined
    assert store.ready_variants(track.id) == ["original", "vocals", "instrumental"]
    for variant in ("original", "vocals", "instrumental"):
        assert store.media_path(track.id, variant).stat().st_size > 100_000
