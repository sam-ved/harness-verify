"""Structured standard-library logging and request correlation context."""

from __future__ import annotations

from contextvars import ContextVar
import logging
import re
import uuid

_REQUEST_ID_CTX: ContextVar[str] = ContextVar("request_id", default="-")
_SAFE_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def get_request_id() -> str:
    """Return the correlation ID bound to the current execution context."""
    return _REQUEST_ID_CTX.get()


def set_request_id(request_id: str) -> object:
    """Bind a correlation ID to the current context and return the reset token."""
    return _REQUEST_ID_CTX.set(request_id)


def reset_request_id(token: object) -> None:
    """Restore the previous correlation ID using the contextvars token."""
    _REQUEST_ID_CTX.reset(token)  # type: ignore[arg-type]


def resolve_request_id(incoming: str | None) -> str:
    """Validate an incoming X-Request-ID or generate a fresh correlation ID."""
    if incoming is not None and _SAFE_REQUEST_ID_PATTERN.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex[:12]


class RequestContextFilter(logging.Filter):
    """Attach the active request correlation ID to every emitted log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure deterministic structured logging using Python's stdlib logging."""
    resolved_level = getattr(logging, level.upper(), None)
    if not isinstance(resolved_level, int):
        resolved_level = logging.INFO

    formatter = logging.Formatter(
        fmt="%(asctime)sZ | %(levelname)s | request_id=%(request_id)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    context_filter = RequestContextFilter()

    app_logger = logging.getLogger("app")
    app_logger.setLevel(resolved_level)
    app_logger.propagate = False

    for existing_handler in list(app_logger.handlers):
        app_logger.removeHandler(existing_handler)

    handler = logging.StreamHandler()
    handler.setLevel(resolved_level)
    handler.setFormatter(formatter)
    handler.addFilter(context_filter)
    app_logger.addHandler(handler)


__all__ = [
    "RequestContextFilter",
    "configure_logging",
    "get_request_id",
    "reset_request_id",
    "resolve_request_id",
    "set_request_id",
]
