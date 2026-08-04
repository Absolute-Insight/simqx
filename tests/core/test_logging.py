"""Logging configuration.

These tests exist because the first version of this module paired
``structlog.stdlib.add_logger_name`` with the native ``WriteLoggerFactory``. The
combination is only exercised when a line is actually logged, so every test passed
until the migration tests logged for the first time — in production the first log
line of a configured process would have raised ``AttributeError``.

The lesson generalises: configuring a logger proves nothing, so each test here
emits a line and reads it back.
"""

import io
import json
import logging
from collections.abc import Iterator

import pytest
import structlog

from simqx.core.logging import configure_logging, get_logger


@pytest.fixture
def captured() -> Iterator[io.StringIO]:
    """Configure logging against a buffer and restore the default afterwards."""
    buffer = io.StringIO()
    configure_logging(debug=False)
    structlog.configure(logger_factory=structlog.WriteLoggerFactory(file=buffer))
    try:
        yield buffer
    finally:
        structlog.reset_defaults()


def _lines(buffer: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]


def test_a_configured_logger_actually_emits(captured: io.StringIO) -> None:
    get_logger('simqx.test').info('thing_happened', count=3)

    (entry,) = _lines(captured)
    assert entry['event'] == 'thing_happened'
    assert entry['count'] == 3
    assert entry['level'] == 'info'
    assert entry['logger'] == 'simqx.test'
    assert entry['timestamp'].endswith('Z')


def test_secrets_are_stripped_by_key_name(captured: io.StringIO) -> None:
    get_logger('simqx.test').info(
        'connected',
        api_key='sk-live-abcdef',
        password='hunter2',
        oauth_access_token='ya29.long',
        user_id='019fcc00-0000-7000-8000-000000000000',
    )

    (entry,) = _lines(captured)
    assert entry['api_key'] == '<redacted>'
    assert entry['password'] == '<redacted>'
    assert entry['oauth_access_token'] == '<redacted>'
    assert entry['user_id'] == '019fcc00-0000-7000-8000-000000000000'
    assert 'hunter2' not in captured.getvalue()
    assert 'sk-live-abcdef' not in captured.getvalue()


def test_exception_info_is_rendered_without_crashing(captured: io.StringIO) -> None:
    """The unhandled-exception handler logs this way, so it must work."""
    try:
        raise RuntimeError('boom')
    except RuntimeError as exc:
        get_logger('simqx.test').error('unhandled_exception', exc_info=exc)

    (entry,) = _lines(captured)
    assert entry['event'] == 'unhandled_exception'
    assert 'RuntimeError: boom' in entry['exception']


def test_levels_below_the_threshold_are_dropped(captured: io.StringIO) -> None:
    configure_logging(debug=False, level=logging.WARNING)
    structlog.configure(logger_factory=structlog.WriteLoggerFactory(file=captured))

    logger = get_logger('simqx.test')
    logger.info('ignored')
    logger.warning('kept')

    events = [entry['event'] for entry in _lines(captured)]
    assert events == ['kept']


def test_debug_mode_renders_for_humans_not_machines() -> None:
    buffer = io.StringIO()
    configure_logging(debug=True)
    structlog.configure(logger_factory=structlog.WriteLoggerFactory(file=buffer))
    try:
        get_logger('simqx.test').info('readable', detail='yes')
        output = buffer.getvalue()
    finally:
        structlog.reset_defaults()

    assert 'readable' in output
    with pytest.raises(json.JSONDecodeError):
        json.loads(output)
