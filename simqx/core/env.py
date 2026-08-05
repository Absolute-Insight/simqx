"""Process environment: read once at startup, typed, validated, frozen.

Environment variables configure the *process* — where the database is, how many
workers to run. Everything an administrator can change at runtime lives in the
database-backed configuration registry instead, so there is no second, invisible
source of truth and no restart required to change product behaviour.

Validation is deliberately loud. A refused boot is a five-minute problem; a
worker fleet silently diverging because Valkey was never configured is a
fortnight of ghost bug reports.
"""

import os
from collections.abc import Mapping
from typing import Final

import msgspec

from simqx.core.errors import ValidationFailedError

ENV_PREFIX: Final = 'SIMQX_'
MIN_SECRET_LENGTH: Final = 32


class Env(msgspec.Struct, frozen=True, kw_only=True):
    """Process-level settings.

    ``secret_key`` is deliberately excluded from ``__repr__``: settings objects
    reach logs and tracebacks, and a signing key that leaks there is a silent
    compromise.
    """

    database_url: str
    secret_key: str = msgspec.field(name='secret_key')
    valkey_url: str | None = None
    workers: int = 1
    debug: bool = False
    public_url: str | None = None
    #: What this process calls itself in an event envelope and in the projector's
    #: bookkeeping. Optional: the container derives host and pid when it is unset, which
    #: is right for compose and wrong for a fleet where an operator wants stable names.
    instance_id: str | None = None

    def __repr__(self) -> str:
        return (
            f'Env(database_url={self.database_url!r}, valkey_url={self.valkey_url!r}, '
            f'workers={self.workers!r}, debug={self.debug!r}, public_url={self.public_url!r}, '
            f'instance_id={self.instance_id!r}, '
            'secret_key=<redacted>)'
        )


def _required(source: Mapping[str, str], name: str) -> str:
    value = source.get(f'{ENV_PREFIX}{name}', '').strip()
    if not value:
        raise ValidationFailedError(f'{ENV_PREFIX}{name} is required.')
    return value


def _int(source: Mapping[str, str], name: str, default: int) -> int:
    raw = source.get(f'{ENV_PREFIX}{name}', '').strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValidationFailedError(f'{ENV_PREFIX}{name} must be an integer.') from exc


def _bool(source: Mapping[str, str], name: str, default: bool) -> bool:
    raw = source.get(f'{ENV_PREFIX}{name}', '').strip().lower()
    if not raw:
        return default
    if raw in {'1', 'true', 'yes', 'on'}:
        return True
    if raw in {'0', 'false', 'no', 'off'}:
        return False
    raise ValidationFailedError(f'{ENV_PREFIX}{name} must be a boolean.')


def load_env(source: Mapping[str, str] | None = None) -> Env:
    """Build settings from a mapping, defaulting to the real environment."""
    source = os.environ if source is None else source

    database_url = _required(source, 'DATABASE_URL')
    secret_key = _required(source, 'SECRET_KEY')
    if len(secret_key) < MIN_SECRET_LENGTH:
        raise ValidationFailedError(f'{ENV_PREFIX}SECRET_KEY must be at least {MIN_SECRET_LENGTH} characters.')

    # Valkey rather than Redis: BSD-3 under the Linux Foundation, where Redis is
    # now AGPL and ENGINEERING.md §3 prohibits that tier in-process. The protocol
    # is the same, so a `redis://` URL is accepted here and normalised by the
    # client — the setting is named for the server SIMQX supports and tests.
    valkey_url = source.get(f'{ENV_PREFIX}VALKEY_URL', '').strip() or None
    workers = _int(source, 'WORKERS', 1)
    if workers < 1:
        raise ValidationFailedError(f'{ENV_PREFIX}WORKERS must be at least 1.')
    if workers > 1 and valkey_url is None:
        # ENGINEERING.md §4. Revocations, config invalidation and scheduled work
        # all coordinate through Valkey; several workers without it diverge
        # silently, which is strictly worse than refusing to start.
        raise ValidationFailedError(
            f'{ENV_PREFIX}VALKEY_URL is required when {ENV_PREFIX}WORKERS is greater than 1: '
            'shared state has nowhere to live.'
        )

    return Env(
        database_url=database_url,
        secret_key=secret_key,
        valkey_url=valkey_url,
        workers=workers,
        debug=_bool(source, 'DEBUG', default=False),
        public_url=source.get(f'{ENV_PREFIX}PUBLIC_URL', '').strip() or None,
        instance_id=source.get(f'{ENV_PREFIX}INSTANCE_ID', '').strip() or None,
    )


__all__ = ['ENV_PREFIX', 'MIN_SECRET_LENGTH', 'Env', 'load_env']
