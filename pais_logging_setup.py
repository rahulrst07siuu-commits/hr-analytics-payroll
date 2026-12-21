"""Application logging (rotating file + console). Never logs payroll values or identifiers."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

import pais_config as config

_CONFIGURED = False


def get_logger(name: str = "pais") -> logging.Logger:
    global _CONFIGURED
    root = logging.getLogger("pais")
    if not _CONFIGURED:
        root.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        try:
            fh = RotatingFileHandler(config.log_dir() / "pais.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
            fh.setFormatter(fmt)
            root.addHandler(fh)
        except OSError:  # read-only environments: fall back to console only
            pass
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
        root.propagate = False
        _CONFIGURED = True
    return root if name == "pais" else logging.getLogger(name if name.startswith("pais") else f"pais.{name}")
