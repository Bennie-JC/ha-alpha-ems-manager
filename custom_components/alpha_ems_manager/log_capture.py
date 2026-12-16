"""Bounded, privacy-safe summary of the integration's own warnings and errors.

Home Assistant's ``error_log`` route is not always reachable, so the
diagnostics carry counts of the integration's own WARNING and ERROR records
since startup plus the last few masked messages. Only records logged under
the package logger are seen; records of other loggers are not.
"""

from __future__ import annotations

import logging
import re
from collections import deque
from datetime import UTC, datetime
from typing import Any

PACKAGE_LOGGER = __package__ or "custom_components.alpha_ems_manager"
MAX_MESSAGES = 5
MAX_MESSAGE_CHARS = 200

_URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://\S+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_ENTITY_ID = re.compile(r"\b[a-z][a-z0-9_]*\.[a-z0-9][a-z0-9_]*\b")
_TOKEN = re.compile(r"\w{24,}")
# A cut can leave the head of a token or URL; drop the dangling word run.
_TRAILING_FRAGMENT = re.compile(r"[\w.:/@+%=-]+$")


def mask_message(text: str) -> str:
    """Mask URLs, e-mail addresses, entity ids and long tokens."""
    text = _URL.sub("<url>", text)
    text = _EMAIL.sub("<email>", text)
    text = _ENTITY_ID.sub("<entity>", text)
    return _TOKEN.sub("<token>", text)


def sanitise_message(text: str) -> str:
    """Mask, cap at 200 characters, then mask again (second pass)."""
    masked = mask_message(text)
    if len(masked) > MAX_MESSAGE_CHARS:
        cut = masked[:MAX_MESSAGE_CHARS]
        if masked[MAX_MESSAGE_CHARS][:1].strip() and cut[-1:].strip():
            cut = _TRAILING_FRAGMENT.sub("", cut)
        masked = cut
    return mask_message(masked)


class LogSummaryHandler(logging.Handler):
    """Count WARNING and ERROR records and keep the last masked messages."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.errors = 0
        self.warnings = 0
        self.since = datetime.now(UTC).isoformat()
        self.last: deque[dict[str, str]] = deque(maxlen=MAX_MESSAGES)

    def emit(self, record: logging.LogRecord) -> None:
        # Never raise and never log: a failure here is silently dropped.
        try:
            if record.levelno >= logging.ERROR:
                self.errors += 1
                level = "ERROR"
            elif record.levelno >= logging.WARNING:
                self.warnings += 1
                level = "WARNING"
            else:
                return
            # getMessage() carries no traceback, unlike Formatter.format().
            message = sanitise_message(record.getMessage())
            self.last.append({"level": level, "message": message})
        except Exception:  # noqa: BLE001
            return

    def summary(self) -> dict[str, Any]:
        return {
            "errors": self.errors,
            "warnings": self.warnings,
            "since": self.since,
            "last": [dict(item) for item in self.last],
        }


def find_handler() -> LogSummaryHandler | None:
    for handler in logging.getLogger(PACKAGE_LOGGER).handlers:
        if isinstance(handler, LogSummaryHandler):
            return handler
    return None


def attach_handler() -> LogSummaryHandler:
    """Attach one handler to the package logger (idempotent)."""
    existing = find_handler()
    if existing is not None:
        return existing
    handler = LogSummaryHandler()
    logging.getLogger(PACKAGE_LOGGER).addHandler(handler)
    return handler


def detach_handler() -> None:
    logger = logging.getLogger(PACKAGE_LOGGER)
    for handler in list(logger.handlers):
        if isinstance(handler, LogSummaryHandler):
            logger.removeHandler(handler)


def log_summary() -> dict[str, Any]:
    """Summary for diagnostics; zeros when no handler is attached."""
    handler = find_handler()
    if handler is None:
        return {"errors": 0, "warnings": 0, "since": None, "last": []}
    return handler.summary()
