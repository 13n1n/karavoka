"""WhisperX /karaoke client returning word-level timestamps."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {500, 502, 503, 504}


class WhisperXError(RuntimeError):
    pass


class WhisperXClient:
    def __init__(self, base_url: str, timeout: float = 900.0, retries: int = 2):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.session = requests.Session()

    def transcribe(
        self,
        audio_path: Path,
        language: str = "auto",
        beam_size: int = 5,
        progress_cb=None,
    ) -> dict:
        last_error: Exception | None = None
        payload: dict | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                log.warning("whisperx: retrying after failure (%s/%s): %s", attempt, self.retries, last_error)
                time.sleep(3 * attempt)
            try:
                payload = self._post(audio_path, language, beam_size)
                break
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status not in RETRYABLE_STATUS:
                    raise WhisperXError(f"whisperx failed: HTTP {status}: {exc.response.text[:300]}") from exc
                last_error = exc
        if payload is None:
            raise WhisperXError(f"whisperx unreachable after {self.retries + 1} attempts") from last_error
        if progress_cb:
            progress_cb(100.0)
        return payload

    def _post(self, audio_path: Path, language: str, beam_size: int) -> dict:
        with audio_path.open("rb") as fh:
            response = self.session.post(
                f"{self.base_url}/karaoke",
                files={"file": (audio_path.name, fh, "application/octet-stream")},
                data={"language": language, "beam_size": str(beam_size)},
                timeout=self.timeout,
            )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "segments" not in payload:
            raise WhisperXError(f"unexpected whisperx response shape: {str(payload)[:300]}")
        return payload
