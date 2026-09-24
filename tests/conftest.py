from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from karavoka.config import Config
from karavoka.tracks import TrackStore

RICKROLL_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
RICKROLL_ID = "dQw4w9WgXcQ"


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture()
def config(data_dir: Path) -> Config:
    cfg = Config()
    cfg.data_dir = str(data_dir)
    return cfg


@pytest.fixture()
def store(data_dir: Path) -> TrackStore:
    return TrackStore(data_dir)
