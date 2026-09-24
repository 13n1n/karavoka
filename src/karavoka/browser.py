"""Cookie harvesting with a Chromium browser when yt-dlp hits a bot check."""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger(__name__)

CHROME_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-dev-shm-usage",
]
CONSENT_SELECTORS = (
    "button[aria-label*='Accept all']",
    "button[aria-label*='Accept the use']",
    "button[aria-label*='Reject all']",
    "tp-yt-paper-button[aria-label*='Accept']",
    "button::-p-text(Accept all)",
)


class BrowserHarvestError(RuntimeError):
    pass


def ensure_display() -> str | None:
    """Return a usable DISPLAY, starting Xvfb :99 when possible (container)."""
    import os
    import shutil
    import subprocess

    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    xvfb = shutil.which("Xvfb")
    if not xvfb:
        return None
    log.info("starting Xvfb on :99 for headful cookie harvest")
    subprocess.Popen(
        [xvfb, ":99", "-screen", "0", "1280x720x24"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    time.sleep(1.0)
    os.environ["DISPLAY"] = ":99"
    return ":99"


def _collect(page, settle_seconds: int) -> list[dict[str, Any]]:
    import contextlib

    for selector in CONSENT_SELECTORS:
        with contextlib.suppress(Exception):
            button = page.locator(selector).first
            if button.count() > 0:
                button.click(timeout=1500)
                time.sleep(0.8)
                break
    time.sleep(max(1, settle_seconds))
    return page.context.cookies(["https://www.youtube.com", "https://youtube.com"])


def harvest_cookies(url: str, settle_seconds: int = 4, headless: bool = True) -> list[dict[str, Any]]:
    """Open the video page in Chromium and return the resulting cookies."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserHarvestError(
            "playwright is not installed; install with `uv sync --extra browser` and `playwright install chromium`"
        ) from exc
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=headless, args=LAUNCH_ARGS)
        except Exception as exc:
            raise BrowserHarvestError(f"failed to launch chromium: {exc}") from exc
        try:
            context = browser.new_context(
                user_agent=CHROME_UA,
                locale="en-US",
                viewport={"width": 1280, "height": 720},
            )
            context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            page = context.new_page()
            log.debug("harvest: opening %s (headless=%s)", url, headless)
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            cookies = _collect(page, settle_seconds)
            log.info("harvest: got %d cookies from %s", len(cookies), url)
            return cookies
        except Exception as exc:
            raise BrowserHarvestError(f"cookie harvest failed: {exc}") from exc
        finally:
            browser.close()
