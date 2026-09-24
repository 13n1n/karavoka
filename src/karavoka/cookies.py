"""yt-dlp error classification and Netscape cookie jar management."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

BOT_CHECK_MARKERS = (
    "sign in to confirm you're not a bot",
    "confirm you're not a bot",
    "please include this cookie",
    "http error 403",
    "suspicious traffic",
    "too many requests",
)
AGE_MARKERS = (
    "age-restricted",
    "confirm your age",
    "sign in to confirm your age",
    "inappropriate for some users",
)
UNAVAILABLE_MARKERS = (
    "video unavailable",
    "private video",
    "members-only",
    "members only",
    "removed by the uploader",
    "this video is not available",
    "video has been removed",
    "live event will begin",
    "premiere",
)
NETWORK_MARKERS = (
    "unable to download webpage",
    "getaddrinfo",
    "name or service not known",
    "temporary failure in name resolution",
    "connection reset",
    "connection refused",
    "timed out",
    "network",
    "ssl",
)

ERROR_KINDS = ("bot_check", "age_restricted", "unavailable", "network", "other")


def classify_ytdlp_error(text: str) -> str:
    lowered = (text or "").lower()

    def matches(markers: tuple[str, ...]) -> bool:
        return any(marker in lowered for marker in markers)

    if matches(AGE_MARKERS):
        return "age_restricted"
    if matches(UNAVAILABLE_MARKERS):
        return "unavailable"
    if matches(BOT_CHECK_MARKERS):
        return "bot_check"
    if matches(NETWORK_MARKERS):
        return "network"
    return "other"


def to_netscape(cookies: list[dict[str, Any]], domain: str = ".youtube.com") -> str:
    lines = ["# Netscape HTTP Cookie File", "# https://curl.se/docs/http-cookies.html"]
    epoch = int(time.time())
    for cookie in cookies:
        cookie_domain = str(cookie.get("domain") or domain)
        if not cookie_domain.startswith("."):
            cookie_domain = "." + cookie_domain.lstrip(".")
        name = str(cookie.get("name", ""))
        value = str(cookie.get("value", ""))
        if not name:
            continue
        expires = cookie.get("expires", -1)
        expiry = int(expires) if isinstance(expires, (int, float)) and expires > 0 else epoch + 3600 * 24 * 365
        secure = "TRUE" if cookie.get("secure") else "FALSE"
        path = str(cookie.get("path") or "/")
        lines.append("\t".join([cookie_domain, "TRUE", path, secure, str(expiry), name, value]))
    return "\n".join(lines) + "\n"


class CookieJar:
    """Persists harvested cookies plus harvest bookkeeping for cooldowns."""

    def __init__(self, data_dir: Path):
        self.cookies_dir = data_dir / "cookies"
        self.cookies_file = self.cookies_dir / "cookies.txt"
        self.state_path = data_dir / ".cookie_state.yaml"

    def exists(self) -> bool:
        return self.cookies_file.is_file() and self.cookies_file.stat().st_size > 0

    def _state(self) -> dict:
        if self.state_path.is_file():
            return yaml.safe_load(self.state_path.read_text(encoding="utf-8")) or {}
        return {}

    def _save_state(self, state: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(yaml.safe_dump(state, sort_keys=False), encoding="utf-8")

    def can_harvest(self, cooldown_seconds: int) -> bool:
        state = self._state()
        last = state.get("last_harvest")
        return not isinstance(last, (int, float)) or (time.time() - last) >= cooldown_seconds

    def record_harvest(self, ok: bool, detail: str = "", cookies_count: int = 0) -> None:
        log.info("cookie harvest %s (%s, %d cookies)", "ok" if ok else "failed", detail or "-", cookies_count)
        state = self._state()
        if ok:
            state["last_harvest"] = time.time()
            state["last_cookies"] = cookies_count
        attempts = state.get("attempts", [])
        attempts.append({"ok": ok, "detail": detail[:300], "at": time.time()})
        state["attempts"] = attempts[-20:]
        self._save_state(state)

    def save(self, cookies: list[dict[str, Any]]) -> Path:
        self.cookies_dir.mkdir(parents=True, exist_ok=True)
        self.cookies_file.write_text(to_netscape(cookies), encoding="utf-8")
        return self.cookies_file
