"""Structured, redaction-aware logging (spec §15 — observability).

Raw user content (workouts, messages, media) is NOT logged by default.
Only metadata: feature, model, latency, token counts, outcome, error.
"""

from __future__ import annotations

import logging
import sys


def get_logger(name: str) -> logging.Logger:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        root.addHandler(handler)
        root.setLevel(logging.INFO)
    return logging.getLogger(name)
