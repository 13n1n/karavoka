"""Application-wide logging configuration."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def _is_ours(handler: logging.Handler) -> bool:
    return getattr(handler, "_karavoka", False)


def configure_logging(level: str = "info", log_file: str | Path | None = None) -> None:
    """Idempotent stdlib logging setup: stderr (and optional file) with a uniform format."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    if not any(_is_ours(handler) for handler in root.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(formatter)
        handler._karavoka = True
        root.addHandler(handler)
    if log_file and not any(_is_ours(h) and isinstance(h, logging.FileHandler) for h in root.handlers):
        file_handler = logging.FileHandler(Path(log_file), encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler._karavoka = True
        root.addHandler(file_handler)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("waitress").setLevel(logging.WARNING)
    logging.captureWarnings(True)
