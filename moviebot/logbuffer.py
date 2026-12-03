"""Keeps the last log lines in memory so /logs can show them in the control bot chat.
Secrets (tokens, Mongo URI, keys, sessions) are masked before anything is shown."""
import logging
import re
from collections import deque

_LINES = deque(maxlen=500)
_MASKS = [
    (re.compile(r"mongodb(?:\+srv)?://\S+", re.I), "mongodb://***"),
    (re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}\b"), "<bot-token>"),
    (re.compile(r"\b[0-9a-fA-F]{32}\b"), "<key>"),
    (re.compile(r"[A-Za-z0-9_\-]{80,}"), "<secret>"),
]


def mask(text: str) -> str:
    for pattern, repl in _MASKS:
        text = pattern.sub(repl, text)
    return text


class _Handler(logging.Handler):
    def emit(self, record):
        try:
            _LINES.append(mask(self.format(record)))
        except Exception:
            pass


def install():
    handler = _Handler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
    logging.getLogger().addHandler(handler)


def tail(count=40) -> str:
    return "\n".join(list(_LINES)[-count:])
