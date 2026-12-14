"""karavoka — karaoke web app: yt-dlp + Demucs + WhisperX with canvas captions."""

from __future__ import annotations

import logging
import socket
import sys
from pathlib import Path

from .config import Config, load_config
from .logging_setup import configure_logging

__version__ = "0.1.0"

log = logging.getLogger(__name__)


def _version() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version

        return version("karavoka")
    except PackageNotFoundError:
        return __version__


def _probe_services(config: Config) -> None:
    import requests

    probes = [("whisperx", config.services.whisperx_url)]
    if config.demucs.backend != "openvino":
        probes.append(("demucs", config.services.demucs_url))
    for name, url in probes:
        try:
            response = requests.get(f"{url}/health", timeout=2)
            if response.ok:
                model = response.json().get("model", "unknown model")
                log.info("%s service %s/health ok (%s)", name, url, model)
            else:
                log.warning("%s service %s/health returned HTTP %s", name, url, response.status_code)
        except Exception as exc:
            log.warning("%s service %s/health unreachable: %s", name, url, exc)


def _check_port_free(host: str, port: int) -> None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
    except OSError as exc:
        log.error(
            "cannot bind %s:%s (%s) — address already in use? "
            "Set server.port in config.yaml or KARAVOKA_SERVER__PORT and restart",
            host,
            port,
            exc,
        )
        sys.exit(1)


def main() -> None:
    config = load_config()
    configure_logging(config.server.log_level, config.server.log_file)
    log.info(
        "karavoka %s | %s backend | config: %s | data dir: %s",
        _version(),
        config.server.backend,
        config.source,
        Path(config.data_dir).resolve(),
    )
    if config.source == "defaults":
        log.warning(
            "no config file loaded (cwd=%s) — using defaults; copy config.example.yaml to config.yaml "
            "or point KARAVOKA_CONFIG at one",
            Path.cwd(),
        )
    _probe_services(config)

    from .app import create_app

    app = create_app(recover=True)
    host, port = config.server.host, config.server.port
    _check_port_free(host, port)
    log.info("listening on http://%s:%s", host, port)
    try:
        if config.server.backend == "waitress":
            from waitress import serve

            serve(app, host=host, port=port, threads=8)
        else:
            app.run(host=host, port=port, threaded=True, debug=True, use_reloader=False)
    except OSError as exc:
        log.error(
            "cannot bind %s:%s (%s) — address already in use? "
            "Set server.port in config.yaml or KARAVOKA_SERVER__PORT and restart",
            host,
            port,
            exc,
        )
        sys.exit(1)
