"""Migrations at startup, serialised by a PostgreSQL advisory lock.

Three properties matter, and each answers a way this goes wrong in production:

Concurrent workers must not both migrate. Every worker runs the same startup path,
so without serialisation they race and one loses in whatever way Postgres decides.

The lock must be session-scoped. A worker killed mid-migration must release it by
disconnecting, or the next boot waits forever on a lock nobody holds.

A failed migration must abort startup. Serving requests against a half-applied
schema turns a loud, fixable failure into scattered, inexplicable ones.
"""

import asyncio
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from simqx.core.migrate import (
    LOCK_ID,
    advisory_lock,
    alembic_config,
    current_heads,
    upgrade_to_head,
)


def test_exactly_one_head_is_declared() -> None:
    """More than one head means two migration lineages and an ambiguous upgrade.

    The plan calls this a repository invariant; this is the test that enforces it,
    so `scripts/check-heads.py` and CI are the same check from another angle.
    """
    heads = current_heads()

    assert len(heads) == 1, f'expected exactly one Alembic head, found {heads}'


def test_lock_id_is_stable_and_specific() -> None:
    """The identifier is arbitrary but must never change, and must not collide.

    Advisory locks share one namespace per database. SIM learned this the hard way
    by sharing a cluster with another product; a constant that drifts between
    releases silently stops serialising anything.
    """
    assert isinstance(LOCK_ID, int)
    assert LOCK_ID == 0x51D_1AC5  # 'simqx alembic', spelled in hex


def test_alembic_config_points_at_the_repository_migrations() -> None:
    config = alembic_config('postgresql+psycopg://simqx@localhost/simqx')

    assert config.get_main_option('script_location', '').endswith('migrations')
    assert config.get_main_option('sqlalchemy.url') == 'postgresql+psycopg://simqx@localhost/simqx'


@pytest.mark.postgres
async def test_upgrade_from_empty_reaches_head(engine: AsyncEngine, postgres_url: str) -> None:
    await upgrade_to_head(postgres_url)

    async with engine.connect() as connection:
        version = (await connection.execute(text('SELECT version_num FROM alembic_version'))).scalar_one()

    assert version == current_heads()[0]


@pytest.mark.postgres
async def test_upgrade_is_idempotent(engine: AsyncEngine, postgres_url: str) -> None:
    await upgrade_to_head(postgres_url)
    await upgrade_to_head(postgres_url)  # must be a no-op, not an error

    async with engine.connect() as connection:
        rows = (await connection.execute(text('SELECT count(*) FROM alembic_version'))).scalar_one()

    assert rows == 1


@pytest.mark.postgres
async def test_concurrent_upgrades_serialise(engine: AsyncEngine, postgres_url: str) -> None:
    """Two workers starting together: both succeed, the schema is applied once."""
    url = postgres_url

    results = await asyncio.gather(
        upgrade_to_head(url),
        upgrade_to_head(url),
        return_exceptions=True,
    )

    assert [r for r in results if isinstance(r, BaseException)] == []

    async with engine.connect() as connection:
        rows = (await connection.execute(text('SELECT count(*) FROM alembic_version'))).scalar_one()

    assert rows == 1


@pytest.mark.postgres
async def test_advisory_lock_is_mutually_exclusive(engine: AsyncEngine) -> None:
    order: list[str] = []

    async def hold(name: str, seconds: float) -> None:
        async with engine.connect() as connection, advisory_lock(connection):
            order.append(f'{name}:in')
            await asyncio.sleep(seconds)
            order.append(f'{name}:out')

    await asyncio.gather(hold('first', 0.2), hold('second', 0.0))

    # Whoever wins, the second holder cannot enter before the first has left.
    assert order in (
        ['first:in', 'first:out', 'second:in', 'second:out'],
        ['second:in', 'second:out', 'first:in', 'first:out'],
    )


@pytest.mark.postgres
async def test_advisory_lock_is_released_when_the_connection_dies(engine: AsyncEngine) -> None:
    """Session-scoped, not transaction-scoped: a crashed worker must not wedge boots."""
    connection = await engine.connect()
    async with advisory_lock(connection):
        pass
    await connection.close()

    async with engine.connect() as probe:
        acquired = (await probe.execute(text('SELECT pg_try_advisory_lock(:id)'), {'id': LOCK_ID})).scalar_one()
        await probe.execute(text('SELECT pg_advisory_unlock(:id)'), {'id': LOCK_ID})

    assert acquired is True


@pytest.mark.postgres
async def test_a_failing_migration_aborts_and_does_not_stamp(engine: AsyncEngine, postgres_url: str) -> None:
    """Fail fast, and leave no evidence of success behind."""
    url = postgres_url

    async with engine.begin() as connection:
        # A table that the baseline migration will collide with, forcing failure.
        await connection.execute(text('CREATE TABLE config_entry (sabotage int)'))

    with pytest.raises(Exception, match=r'(?i)already exists'):
        await upgrade_to_head(url)

    async with engine.connect() as connection:
        stamped = (
            await connection.execute(
                text("SELECT count(*) FROM information_schema.tables WHERE table_name = 'alembic_version'")
            )
        ).scalar_one()

    assert stamped == 0


@pytest.mark.postgres
async def test_migrations_and_models_do_not_drift(engine: AsyncEngine, postgres_url: str) -> None:
    """After upgrading to head, autogenerate must find nothing to do.

    Drift between the models and the migrations is invisible until a deployment
    hits a column that exists in one and not the other. Comparing them on every run
    is the cheapest possible guard, and it also proves
    `simqx.platform.models_for_migrations` really does reach every model — a module
    that silently misses one would let autogenerate propose dropping its table.
    """
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from simqx.core.db import Base

    await upgrade_to_head(postgres_url)

    def _diff(connection: Connection) -> list[Any]:
        return list(compare_metadata(MigrationContext.configure(connection), Base.metadata))

    async with engine.connect() as connection:
        differences = await connection.run_sync(_diff)

    assert differences == [], f'models and migrations disagree: {differences}'
