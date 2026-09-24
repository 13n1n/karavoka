import json
from pathlib import Path

import pytest
import responses

from karavoka.services.demucs_client import DemucsClient, DemucsError

BASE = "http://demucs.test"
UUID = "0415d397-1111"


def _enqueue(responses, uuid=UUID):
    responses.post(f"{BASE}/separate", json={"uuid": uuid, "status_url": f"/task/{uuid}"}, status=202)


def test_separate_happy_path(tmp_path: Path, caplog):
    import logging

    audio = tmp_path / "song.opus"
    audio.write_bytes(b"audio-bytes")
    progress = []
    with responses.RequestsMock() as rsps:
        _enqueue(rsps)
        rsps.get(f"{BASE}/task/{UUID}", json={"uuid": UUID, "status": "queued", "progress": 0.0})
        rsps.get(f"{BASE}/task/{UUID}", json={"uuid": UUID, "status": "running", "progress": 42.5})
        rsps.get(
            f"{BASE}/task/{UUID}",
            json={
                "uuid": UUID,
                "status": "done",
                "progress": 100.0,
                "files": {"vocals": f"/task/{UUID}/file/vocals", "other": f"/task/{UUID}/file/other"},
            },
        )
        rsps.get(f"{BASE}/task/{UUID}/file/vocals", body=b"VOCALS")
        rsps.get(f"{BASE}/task/{UUID}/file/other", body=b"OTHER")
        client = DemucsClient(BASE, timeout=1)
        with caplog.at_level(logging.INFO, logger="karavoka.services.demucs_client"):
            stems = client.separate(audio, tmp_path / "stems", progress_cb=progress.append, poll_interval=0)
    assert stems["vocals"].read_bytes() == b"VOCALS"
    assert stems["instrumental"].read_bytes() == b"OTHER"
    assert stems["instrumental"].name == "other.opus"
    assert progress == [0.0, 42.5, 100.0, 100.0]
    assert f"task {UUID} submitted" in caplog.text
    assert "at ~40%" in caplog.text
    assert caplog.text.count(" at ~") == 1
    assert "stems downloaded" in caplog.text


def test_separate_failed_job(tmp_path: Path):
    audio = tmp_path / "song.opus"
    audio.write_bytes(b"x")
    with responses.RequestsMock() as rsps:
        _enqueue(rsps)
        rsps.get(f"{BASE}/task/{UUID}", json={"uuid": UUID, "status": "failed", "error": "cuda died"})
        client = DemucsClient(BASE, timeout=1)
        with pytest.raises(DemucsError, match="cuda died"):
            client.separate(audio, tmp_path / "stems", poll_interval=0)


def test_separate_evicted_task_raises(tmp_path: Path):
    audio = tmp_path / "song.opus"
    audio.write_bytes(b"x")
    with responses.RequestsMock() as rsps:
        _enqueue(rsps)
        rsps.get(f"{BASE}/task/{UUID}", status=404)
        client = DemucsClient(BASE, timeout=1)
        with pytest.raises(DemucsError, match="vanished"):
            client.separate(audio, tmp_path / "stems", poll_interval=0)


def test_separate_rejects_oversized_upload(tmp_path: Path):
    audio = tmp_path / "song.opus"
    audio.write_bytes(b"x" * (100 * 1024 * 1024 + 1))
    with responses.RequestsMock():
        client = DemucsClient(BASE, timeout=1)
        with pytest.raises(DemucsError, match="too large"):
            client.separate(audio, tmp_path / "stems")


def test_separate_timeout(tmp_path: Path, monkeypatch):
    audio = tmp_path / "song.opus"
    audio.write_bytes(b"x")
    clock = iter([0.0, 1.0, 10.0])
    monkeypatch.setattr("karavoka.services.demucs_client.time.monotonic", lambda: next(clock))
    with responses.RequestsMock() as rsps:
        _enqueue(rsps)
        rsps.get(f"{BASE}/task/{UUID}", json={"uuid": UUID, "status": "running", "progress": 10.0})
        client = DemucsClient(BASE, timeout=1)
        with pytest.raises(DemucsError, match="timed out"):
            client.separate(audio, tmp_path / "stems", poll_interval=0, poll_timeout=5)


def test_separate_multipart_upload_fields(tmp_path: Path):
    audio = tmp_path / "song.opus"
    audio.write_bytes(b"payload")

    captured = {}

    def upload_callback(request):
        captured["body"] = request.body
        return 202, {}, json.dumps({"uuid": UUID, "status_url": f"/task/{UUID}"})

    with responses.RequestsMock() as rsps:
        rsps.add_callback("POST", f"{BASE}/separate", callback=upload_callback)
        rsps.get(
            f"{BASE}/task/{UUID}",
            json={
                "uuid": UUID,
                "status": "done",
                "progress": 100.0,
                "files": {"vocals": f"/task/{UUID}/file/vocals", "other": f"/task/{UUID}/file/other"},
            },
        )
        rsps.get(f"{BASE}/task/{UUID}/file/vocals", body=b"V")
        rsps.get(f"{BASE}/task/{UUID}/file/other", body=b"O")
        DemucsClient(BASE, timeout=1).separate(audio, tmp_path / "stems", poll_interval=0)
    body = captured["body"]
    if isinstance(body, bytes):
        body = body.decode("utf-8", "replace")
    assert 'name="file"' in body
    assert "song.opus" in body
