"""Logs em arquivo para diagnosticar falhas geométricas e de processamento."""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler


def log_dir() -> str:
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.path.expanduser("~/.local/state")
    path = os.path.join(base or os.path.expanduser("~"), "PartsMaker3D", "logs")
    os.makedirs(path, exist_ok=True)
    return path


def setup_logging(level: int = logging.INFO) -> str:
    path = os.path.join(log_dir(), "partsmaker3d.log")
    handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(handler)
    if sys.stderr is not None:  # no executável sem console não há stderr
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        root.addHandler(console)
    logging.getLogger("trimesh").setLevel(logging.WARNING)
    return path
