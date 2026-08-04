"""Environment settings: typed, validated, and read exactly once at startup."""

import pytest

from simqx.core.env import Env, load_env
from simqx.core.errors import ValidationFailedError


def test_loads_required_values_from_the_environment() -> None:
    env = load_env(
        {
            'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx',
            'SIMQX_SECRET_KEY': 'x' * 32,
        }
    )

    assert env.database_url == 'postgresql+psycopg://simqx@localhost/simqx'
    assert env.valkey_url is None
    assert env.workers == 1
    assert env.debug is False


def test_missing_required_value_fails_loudly() -> None:
    with pytest.raises(ValidationFailedError, match='SIMQX_DATABASE_URL'):
        load_env({'SIMQX_SECRET_KEY': 'x' * 32})


def test_short_secret_is_refused() -> None:
    """A weak signing key is a silent compromise, so refuse at boot."""
    with pytest.raises(ValidationFailedError, match='SIMQX_SECRET_KEY'):
        load_env({'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx', 'SIMQX_SECRET_KEY': 'short'})


def test_multiple_workers_without_valkey_is_refused() -> None:
    """ENGINEERING.md §4: never more than one worker without Valkey.

    Shared state lives in Valkey; several workers without it silently diverge —
    revocations miss, config caches go stale, scheduled work double-fires.
    """
    with pytest.raises(ValidationFailedError, match='SIMQX_VALKEY_URL'):
        load_env(
            {
                'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx',
                'SIMQX_SECRET_KEY': 'x' * 32,
                'SIMQX_WORKERS': '4',
            }
        )


def test_multiple_workers_with_valkey_is_allowed() -> None:
    env = load_env(
        {
            'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx',
            'SIMQX_SECRET_KEY': 'x' * 32,
            'SIMQX_WORKERS': '4',
            'SIMQX_VALKEY_URL': 'valkey://localhost:6379/0',
        }
    )

    assert env.workers == 4
    assert env.valkey_url == 'valkey://localhost:6379/0'


def test_a_redis_url_is_accepted_for_valkey() -> None:
    """The wire protocol is the same, and operators have `redis://` URLs on hand.

    Refusing the scheme would be pedantry that costs a deployment; the client
    normalises it, and the setting is named for the server SIMQX supports.
    """
    env = load_env(
        {
            'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx',
            'SIMQX_SECRET_KEY': 'x' * 32,
            'SIMQX_VALKEY_URL': 'redis://localhost:6379/0',
        }
    )

    assert env.valkey_url == 'redis://localhost:6379/0'


def test_non_numeric_worker_count_is_refused() -> None:
    with pytest.raises(ValidationFailedError, match='SIMQX_WORKERS'):
        load_env(
            {
                'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx',
                'SIMQX_SECRET_KEY': 'x' * 32,
                'SIMQX_WORKERS': 'lots',
            }
        )


def test_env_is_frozen() -> None:
    """Settings are read once; mutating them at runtime would defeat that."""
    env = load_env({'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx', 'SIMQX_SECRET_KEY': 'x' * 32})

    with pytest.raises(AttributeError):
        env.workers = 8  # type: ignore[misc]


def test_secret_key_is_not_exposed_by_repr() -> None:
    """Settings objects reach logs and tracebacks; the signing key must not."""
    env = load_env(
        {'SIMQX_DATABASE_URL': 'postgresql+psycopg://simqx@localhost/simqx', 'SIMQX_SECRET_KEY': 'sentinel' * 4}
    )

    assert 'sentinel' not in repr(env)
    assert isinstance(env, Env)
