import time

from karavoka.cookies import CookieJar, classify_ytdlp_error, to_netscape


def test_classify_bot_check():
    assert classify_ytdlp_error("ERROR: [youtube] x: Sign in to confirm you're not a bot") == "bot_check"
    assert classify_ytdlp_error("ERROR: unable to download video data: HTTP Error 403: Forbidden") == "bot_check"


def test_classify_age_and_unavailable():
    assert classify_ytdlp_error("ERROR: Sign in to confirm your age") == "age_restricted"
    assert classify_ytdlp_error("ERROR: Video unavailable") == "unavailable"
    assert classify_ytdlp_error("This video is private video") == "unavailable"


def test_classify_network():
    assert classify_ytdlp_error("ERROR: Unable to download webpage: getaddrinfo failed") == "network"


def test_classify_other():
    assert classify_ytdlp_error("ERROR: requested format not available") == "other"
    assert classify_ytdlp_error("") == "other"


def test_to_netscape_format():
    cookies = [
        {
            "domain": ".youtube.com",
            "name": "SID",
            "value": "abc123",
            "path": "/",
            "secure": True,
            "expires": 1800000000,
        },
        {"domain": "youtube.com", "name": "VISITOR_INFO1_LIVE", "value": "xyz", "path": "/", "secure": False},
        {"name": "", "value": "skip me"},
    ]
    text = to_netscape(cookies)
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert lines[0] == ".youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\tabc123"
    assert lines[1].startswith(".youtube.com\tTRUE\t/\tFALSE\t")
    assert len(lines) == 2


def test_cookie_jar_save_and_cooldown(tmp_path):
    jar = CookieJar(tmp_path)
    assert not jar.exists()
    assert jar.can_harvest(300)
    jar.save([{"domain": ".youtube.com", "name": "SID", "value": "v", "path": "/", "secure": True}])
    assert jar.exists()
    assert jar.cookies_file.read_text(encoding="utf-8").startswith("# Netscape")
    jar.record_harvest(ok=True, cookies_count=1)
    assert not jar.can_harvest(300)
    assert jar.can_harvest(0)
    jar.record_harvest(ok=False, detail="launch failed")
    state = jar._state()
    assert state["attempts"][-1]["ok"] is False
    assert isinstance(state["last_harvest"], float)
    assert state["last_harvest"] <= time.time()
