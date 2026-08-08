"""Structured logging.

Logs are JSON in production and human-readable in development. Two rules apply
everywhere: events are named, not sentences, so they can be aggregated; and no
log line carries personal data or message content. Redaction records entity
counts (ENGINEERING.md §6), and the same discipline holds for ordinary logging —
if it is not safe to log, it is not safe to render.
"""

import logging
import sys
from collections.abc import MutableMapping
from typing import Any, Final

import structlog

SENSITIVE_KEYS: Final = frozenset(
    {
        'password',
        'secret',
        'secret_key',
        'token',
        'access_token',
        'refresh_token',
        'id_token',
        'api_key',
        'authorization',
        'cookie',
        'set-cookie',
        'client_secret',
        'credential',
        'private_key',
    }
)

_REDACTED: Final = '<redacted>'


def _redact_sensitive(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Strip values whose key names or suffixes mark them as secrets.

    Name-based rather than value-based: a processor cannot recognise a token by
    looking at it, but callers reliably name them.
    """
    for key in list(event_dict):
        lowered = key.lower()
        if lowered in SENSITIVE_KEYS or lowered.endswith(('_token', '_secret', '_key', '_password')):
            event_dict[key] = _REDACTED
    return event_dict


def configure_logging(*, debug: bool = False, level: int = logging.INFO) -> None:
    """Install the logging configuration. Idempotent; call once at startup."""
    shared: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        # NOT structlog.stdlib.add_logger_name: it reads ``logger.name``, which the
        # native WriteLogger does not have, so the pairing raises AttributeError on
        # the first line actually logged. ``get_logger`` binds the name instead.
        structlog.processors.TimeStamper(fmt='iso', utc=True),
        structlog.processors.StackInfoRenderer(),
        _redact_sensitive,
    ]

    renderer: structlog.typing.Processor = (
        structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty()) if debug else structlog.processors.JSONRenderer()
    )

    structlog.configure(
        processors=[*shared, structlog.processors.format_exc_info, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.WriteLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> Any:
    """A logger with its origin bound.

    The name is bound into the event dict here rather than derived from the
    underlying logger object, because the native writer has no name to derive.
    """
    return structlog.get_logger().bind(logger=name)


__all__ = ['SENSITIVE_KEYS', 'configure_logging', 'get_logger']
