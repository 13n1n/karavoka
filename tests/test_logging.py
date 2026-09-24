import logging

import pytest
import responses

import karavoka as karavoka_main
from karavoka.config import Config
from karavoka.logging_setup import configure_logging


@pytest.fixture()
def clean_logging():
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    root.handlers = []
    yield
    root.handlers = saved_handlers
    root.setLevel(saved_level)


def test_configure_logging_level_and_format(clean_logging, tmp_path):
    configure_logging("debug", tmp_path / "karaoke.log")
    root = logging.getLogger()
    assert root.level == logging.DEBUG
    assert any(isinstance(h, logging.StreamHandler) for h in root.handlers)
    assert any(isinstance(h, logging.FileHandler) for h in root.handlers)
    assert logging.getLogger("urllib3").level == logging.WARNING
    assert logging.getLogger("waitress").level == logging.WARNING


def test_configure_logging_is_idempotent(clean_logging):
    configure_logging("info")
    configure_logging("info")
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_karavoka", False)]
    assert len(ours) == 1


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAVOKA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KARAVOKA_CONFIG", str(tmp_path / "missing-config.yaml"))
    monkeypatch.setenv("KARAVOKA_SERVER__HOST", "127.0.0.1")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_main_banner_and_port_busy(app_env, monkeypatch, caplog, clean_logging):
    import socket

    monkeypatch.setattr(karavoka_main, "_probe_services", lambda config: None)

    def fake_serve(app, **kw):
        raise OSError(98, "Address already in use")

    monkeypatch.setattr("waitress.serve", fake_serve)
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("KARAVOKA_SERVER__PORT", str(port))
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as exit_info:
        karavoka_main.main()
    assert exit_info.value.code == 1
    assert f"cannot bind 127.0.0.1:{port}" in caplog.text
    assert "KARAVOKA_SERVER__PORT" in caplog.text
    assert "no config file loaded" in caplog.text


def test_main_preflight_catches_busy_port(app_env, monkeypatch, caplog, clean_logging):
    import socket

    monkeypatch.setattr(karavoka_main, "_probe_services", lambda config: None)
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy_port = blocker.getsockname()[1]
    monkeypatch.setenv("KARAVOKA_SERVER__PORT", str(busy_port))
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as exit_info:
        karavoka_main.main()
    blocker.close()
    assert exit_info.value.code == 1
    assert f"cannot bind 127.0.0.1:{busy_port}" in caplog.text


def test_main_logs_listening_and_services(app_env, monkeypatch, caplog, clean_logging):
    monkeypatch.setattr(karavoka_main, "_probe_services", lambda config: None)
    serve_calls = {}

    def fake_serve(app, **kw):
        serve_calls.update(kw)

    monkeypatch.setattr("waitress.serve", fake_serve)
    monkeypatch.setenv("KARAVOKA_SERVER__PORT", "8979")
    with caplog.at_level(logging.INFO):
        karavoka_main.main()
    assert "listening on http://127.0.0.1:8979" in caplog.text
    assert "config:" in caplog.text
    assert "data dir:" in caplog.text
    assert serve_calls["port"] == 8979


def test_probe_services_reports_health(app_env, caplog, clean_logging):
    config = Config()
    with responses.RequestsMock() as rsps:
        rsps.get("http://stx/health", json={"status": "ok", "model": "large-v3-turbo"})
        rsps.get("http://dmc/health", body="boom", status=500)
        config.services.whisperx_url = "http://stx"
        config.services.demucs_url = "http://dmc"
        with caplog.at_level(logging.INFO):
            karavoka_main._probe_services(config)
    assert "whisperx service http://stx/health ok (large-v3-turbo)" in caplog.text
    assert "demucs service http://dmc/health returned HTTP 500" in caplog.text
