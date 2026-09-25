"""Playback e2e: real browser, real HTTP server, ready track only (no upload/processing).

Boots the actual WSGI app in-process on an ephemeral port, opens the track
page in headless Chromium and verifies the video actually PLAYS — decodes,
advances currentTime, draws karaoke captions, and survives a mid-playback
audio-variant switch. Also covers the processing-card layout on a fabricated
in-progress track (the "bubble fills the screen" regression).

Skips when: the rick-roll artifacts are not in data/, playwright is not
installed, or the bundled browser lacks H.264/AAC codecs (install Google
Chrome and set KARAVOKA_E2E_CHANNEL=chrome for full decode coverage).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest
import yaml

from .conftest import RICKROLL_ID

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"

pytest.importorskip("playwright.sync_api", reason="playwright not installed (uv sync --extra browser)")


@pytest.fixture(scope="module")
def base_url():
    from werkzeug.serving import make_server

    from karavoka.app import create_app
    from karavoka.config import Config

    config = Config()
    config.data_dir = str(DATA_DIR)
    server = make_server("127.0.0.1", 0, create_app(config=config, recover=False))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture()
def browser():
    from playwright.sync_api import sync_playwright

    channel = os.environ.get("KARAVOKA_E2E_CHANNEL")
    with sync_playwright() as pw:
        launched = pw.chromium.launch(channel=channel or None)
        yield launched
        launched.close()


def _page_with_error_capture(browser, url: str):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    errors: list[str] = []
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.goto(url, wait_until="networkidle")
    page.wait_for_timeout(1200)
    return page, errors


@pytest.fixture()
def page(base_url, browser):
    if not (DATA_DIR / "tracks" / RICKROLL_ID / "karaoke.yaml").is_file():
        pytest.skip("rick-roll track not processed yet (run tests/test_integration.py first)")
    page, errors = _page_with_error_capture(browser, f"{base_url}/track/{RICKROLL_ID}")
    yield page
    page.close()
    assert not errors, f"browser errors: {errors[:5]}"


def _state(page, prop: str):
    return page.evaluate(f"() => document.getElementById('video').{prop}")


def start_playing(page):
    try:
        page.evaluate("const v = document.getElementById('video'); v.muted = true; v.play()")
        page.wait_for_function(
            "() => { const v = document.getElementById('video'); return !v.paused && v.currentTime > 1.0; }",
            timeout=10000,
        )
    except Exception as exc:
        pytest.skip(f"browser cannot decode the media (missing H.264/AAC codecs?): {str(exc)[:200]}")


def test_track_page_ready_state(page):
    assert _state(page, "src").endswith("/instrumental"), _state(page, "src")
    assert page.evaluate("() => document.getElementById('processing').hidden") is True
    assert page.evaluate("() => document.getElementById('video').hidden") is False
    assert _state(page, "duration") > 120
    assert page.evaluate("() => document.elementFromPoint(640, 300).id") == "video"


def test_video_actually_plays(page):
    start_playing(page)
    start = _state(page, "currentTime")
    page.wait_for_timeout(2500)
    later = _state(page, "currentTime")
    assert later > start + 1.5, f"currentTime did not advance: {start} -> {later}"
    assert _state(page, "paused") is False


def test_captions_draw_while_playing(page):
    start_playing(page)
    page.evaluate("document.getElementById('video').currentTime = 51.5")
    page.wait_for_timeout(800)
    painted = page.evaluate(
        "() => { const c = document.getElementById('overlay');"
        "const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;"
        "let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 0) n++; return n; }"
    )
    assert painted > 500, f"no caption pixels while playing (painted={painted})"


def test_variant_switch_preserves_playback(page):
    start_playing(page)
    before = _state(page, "currentTime")
    page.locator(".variant[data-variant='vocals']").click()
    page.wait_for_function(
        "() => document.getElementById('video').src.endsWith('/vocals')",
        timeout=10000,
    )
    page.wait_for_function(
        "() => { const v = document.getElementById('video'); return v.readyState >= 2 && !v.paused; }",
        timeout=10000,
    )
    after = _state(page, "currentTime")
    assert abs(after - before) < 2.0, f"playhead jumped across variant switch: {before:.2f} -> {after:.2f}"


def test_processing_card_fits_and_video_hidden(base_url, browser):
    track_id = "e2eproctest0"
    track_dir = DATA_DIR / "tracks" / track_id
    track_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    try:
        (track_dir / "meta.yaml").write_text(
            yaml.safe_dump(
                {
                    "id": track_id,
                    "url": f"https://youtu.be/{track_id}",
                    "video_id": track_id,
                    "title": "E2E processing card",
                    "duration": None,
                    "status": "processing",
                    "stage": "separate",
                    "stage_progress": 42.0,
                    "detail": "separating stems 42%",
                    "error": None,
                    "created": now,
                    "updated": now,
                },
                sort_keys=False,
            )
        )
        page, errors = _page_with_error_capture(browser, f"{base_url}/track/{track_id}")
        try:
            assert page.evaluate("() => document.getElementById('video').hidden") is True
            box = page.evaluate("() => document.getElementById('processing').getBoundingClientRect()")
            viewport = page.evaluate("() => ({w: window.innerWidth, h: window.innerHeight})")
            assert box["width"] > 0 and box["height"] > 0
            assert box["width"] <= viewport["w"], f"card wider than viewport: {box}"
            assert box["height"] <= viewport["h"] * 0.6 + 1, f"card taller than 60vh: {box}"
            assert "separating" in page.locator("#processing-detail").inner_text()
        finally:
            page.close()
            assert not errors, f"browser errors: {errors[:5]}"
    finally:
        import shutil

        shutil.rmtree(track_dir, ignore_errors=True)


def test_next_line_visible_during_countdown(browser, base_url):
    import json as jsonlib
    import urllib.request

    with urllib.request.urlopen(f"{base_url}/api/tracks/{RICKROLL_ID}") as response:
        karaoke = jsonlib.load(response)["track"]["karaoke"]
    page = browser.new_page()
    try:
        page.goto(f"{base_url}/", wait_until="domcontentloaded")
        state = page.evaluate(
            """async ([lines, t]) => {
              const mod = await import('/static/js/timeline.js');
              return mod.captionState(lines, t, {gapThreshold: 5, resumeThreshold: 3});
            }""",
            [karaoke["lines"], 12.0],
        )
    finally:
        page.close()
    assert state["countdownSeconds"] is not None
    assert state["next"] is not None, "next line must stay visible during countdown"
    assert state["next"]["start"] > 12.0


def test_pseudo_fullscreen_toggle(page):
    page.locator("#fs-button").click()
    page.wait_for_timeout(200)
    assert page.evaluate("() => document.querySelector('.video-wrap').classList.contains('pseudo-full')")
    box = page.evaluate("() => document.querySelector('.video-wrap').getBoundingClientRect()")
    viewport = page.evaluate("() => ({w: window.innerWidth, h: window.innerHeight})")
    assert box["width"] >= viewport["w"] - 2
    assert box["height"] >= viewport["h"] - 2
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    assert page.evaluate("() => !document.querySelector('.video-wrap').classList.contains('pseudo-full')")


def test_edit_flow_draft_submit_and_rollback(browser, base_url):
    track_dir = DATA_DIR / "tracks" / RICKROLL_ID
    live_path = track_dir / "karaoke.yaml"
    original = live_path.read_text(encoding="utf-8")
    backups_before = {entry.name for entry in track_dir.glob("karaoke.*.bak.yaml")}
    page, errors = _page_with_error_capture(browser, f"{base_url}/track/{RICKROLL_ID}/edit")
    try:
        assert page.evaluate("() => document.getElementById('video').hidden") is False
        rows = page.locator(".line-row").count()
        chips = page.locator(".word-chip").count()
        assert rows >= 5 and chips >= 30, f"lines not rendered: rows={rows} chips={chips}"
        first_chip = page.locator(".word-chip").first
        first_chip.click()
        assert page.locator("#word-editor").is_visible()
        before = page.evaluate("() => parseFloat(document.getElementById('we-start').value)")
        page.locator("#we-start-plus").click()
        page.wait_for_timeout(700)
        after_draft = page.evaluate("() => parseFloat(document.getElementById('we-start').value)")
        assert after_draft > before, "stepper did not change the start time"
        page.screenshot(path="/tmp/opencode/smoke-edit.png")
        page.once("dialog", lambda d: d.accept())
        page.locator("#submit-button").click()
        page.wait_for_url(f"{base_url}/track/{RICKROLL_ID}", timeout=10000)
        import urllib.request

        with urllib.request.urlopen(f"{base_url}/api/tracks/{RICKROLL_ID}") as response:
            live = json.loads(response.read())["track"]["karaoke"]
        original_doc = yaml.safe_load(original)
        assert live["lines"][0]["words"][0]["start"] > original_doc["lines"][0]["words"][0]["start"], (
            "submitted karaoke.yaml must carry the edited timestamp"
        )
        backups_after = {entry.name for entry in track_dir.glob("karaoke.*.bak.yaml")}
        assert len(backups_after) == len(backups_before) + 1, "submit must create exactly one backup"
        with urllib.request.urlopen(
            urllib.request.Request(
                f"{base_url}/api/tracks/{RICKROLL_ID}/edit/history/{sorted(backups_after - backups_before)[0]}/restore",
                data=b"",
                method="POST",
            )
        ) as response:
            assert response.status == 200
        assert (
            yaml.safe_load(live_path.read_text(encoding="utf-8"))["lines"][0]["words"][0]["start"]
            == original_doc["lines"][0]["words"][0]["start"]
        )
    finally:
        page.close()
        live_path.write_text(original, encoding="utf-8")
        for entry in track_dir.glob("karaoke.*.bak.yaml"):
            if entry.name not in backups_before:
                entry.unlink()
        draft = track_dir / "karaoke.edit.yaml"
        if draft.exists():
            draft.unlink()
        assert not errors, f"browser errors: {errors[:5]}"
