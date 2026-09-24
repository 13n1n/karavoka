from pathlib import Path

import pytest
import responses

from karavoka.services.whisperx_client import WhisperXClient, WhisperXError

BASE = "http://whisperx.test"

PAYLOAD = {
    "language": "en",
    "text": "never gonna give you up",
    "segments": [
        {
            "start": 0.1,
            "end": 2.0,
            "text": "never gonna give you up",
            "words": [
                {"word": "never", "start": 0.1, "end": 0.4, "probability": None},
                {"word": "gonna", "start": 0.5, "end": 0.8, "probability": None},
                {"word": "give", "start": 0.9, "end": 1.1, "probability": None},
                {"word": "you", "start": 1.2, "end": 1.4, "probability": None},
                {"word": "up", "start": 1.5, "end": 2.0, "probability": None},
            ],
        }
    ],
}


def test_transcribe_parses_words(tmp_path: Path):
    audio = tmp_path / "vocals.opus"
    audio.write_bytes(b"x")
    progress = []
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/karaoke", json=PAYLOAD)
        client = WhisperXClient(BASE, retries=0)
        result = client.transcribe(audio, language="auto", beam_size=5, progress_cb=progress.append)
    assert result["language"] == "en"
    assert result["segments"][0]["words"][0]["word"] == "never"
    assert progress == [100.0]


def test_transcribe_retries_on_502(tmp_path, monkeypatch):
    audio = tmp_path / "vocals.opus"
    audio.write_bytes(b"x")
    monkeypatch.setattr("karavoka.services.whisperx_client.time.sleep", lambda s: None)
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/karaoke", status=502, json={"error": "busy"})
        rsps.post(f"{BASE}/karaoke", json=PAYLOAD)
        client = WhisperXClient(BASE, retries=1)
        result = client.transcribe(audio)
    assert result["text"].startswith("never")


def test_transcribe_fails_on_400(tmp_path):
    audio = tmp_path / "vocals.opus"
    audio.write_bytes(b"x")
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/karaoke", status=400, json={"error": "bad audio"})
        client = WhisperXClient(BASE, retries=2)
        with pytest.raises(WhisperXError, match="400"):
            client.transcribe(audio)


def test_transcribe_rejects_bad_shape(tmp_path):
    audio = tmp_path / "vocals.opus"
    audio.write_bytes(b"x")
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/karaoke", json={"unexpected": True})
        client = WhisperXClient(BASE, retries=0)
        with pytest.raises(WhisperXError, match="shape"):
            client.transcribe(audio)
