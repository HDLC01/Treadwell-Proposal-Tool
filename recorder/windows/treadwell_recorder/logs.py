"""The recorder's log: %LOCALAPPDATA%\\Treadwell Call Recorder\\recorder.log, about 1 MB kept x 3.

It says what happened (polled, started, stopped and why, made N segments, sent, queued) and never
what was said: the code logs no transcript text. As a second guard, every line (tracebacks too) has
the recorder key and anything shaped like one (`twrec_...`) replaced with "[recorder key]".
"""
from __future__ import annotations

import logging
import logging.handlers
import re
import time
from pathlib import Path
from typing import Callable, Iterable

KEY_SHAPE = re.compile(r"twrec_[A-Za-z0-9_\-]+")
HIDDEN = "[recorder key]"


class RedactingFormatter(logging.Formatter):
    converter = time.gmtime

    def __init__(self, secrets: Callable[[], Iterable[str]]) -> None:
        super().__init__("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in self.secrets() or ():
            if secret:
                text = text.replace(secret, HIDDEN)
        return KEY_SHAPE.sub(HIDDEN, text)


def setup(path: Path, secrets: Callable[[], Iterable[str]], name: str = "recorder") -> logging.Logger:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger(name)
    log.setLevel(logging.INFO)
    log.propagate = False
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(RedactingFormatter(secrets))
    log.addHandler(handler)
    return log


def close(log: logging.Logger) -> None:
    for h in list(log.handlers):
        h.close()
        log.removeHandler(h)
