"""Allowlisted operational events only. No prompts, URLs, credentials or audio."""

import json
import logging
import time
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path

trace = ContextVar("shopping_turn", default="")
logger = logging.getLogger("loom.shopping")
logger.propagate = False
logger.setLevel(logging.INFO)


def configure(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        folder / "shopping.log", maxBytes=2_000_000, backupCount=3, encoding="utf8"
    )
    logger.addHandler(handler)


def event(stage, **fields):
    from core.config import evaluation_settings

    if logger.handlers and evaluation_settings.get() is None:
        logger.info(
            json.dumps(
                {"ts": round(time.time(), 3), "turn": trace.get(), "stage": stage, **fields},
                default=str,
            )
        )
