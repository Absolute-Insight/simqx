"""Running migrations at startup, serialised by a PostgreSQL advisory lock.

Every worker runs the same startup path, so without serialisation they race. The
lock is **session-scoped** rather than transaction-scoped on purpose: a worker
killed mid-migration releases it by disconnecting, where a transaction-scoped lock
held by a wedged transaction would block every future boot.

A failed migration aborts startup. Serving requests against a half-applied schema
converts one loud, fixable failure into many quiet, inexplicable ones.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection

from simqx.core.db import normalise_url
from simqx.core.logging import get_logger

logger = get_logger(__name__)

MIGRATIONS_DIR: Final = Path(__file__).resolve().parent.parent.parent / 'migrations'

# Advisory locks share one namespace per database, so this identifier must be
# specific to SIMQX and must never change between releases — a drifting constant
# silently stops serialising anything. Spelled in hex for 'simqx alembic'.
LOCK_ID: Final = 0x51D_1AC5


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option('script_location', str(MIGRATIONS_DIR))
    config.set_main_option('sqlalchemy.url', str(url))
    return config


def current_heads() -> tuple[str, ...]:
    """The head revisions declared in the repository.

    Exactly one is a repository invariant (ENGINEERING.md §5): two heads mean two
    lineages and an ambiguous upgrade target.
    """
    script = ScriptDirectory(str(MIGRATIONS_DIR))
    return tuple(script.get_heads())


@asynccontextmanager
async def advisory_lock(connection: AsyncConnection) -> AsyncIterator[None]:
    """Hold the session-level migration lock for the duration of the block."""
    await connection.execute(text('SELECT pg_advisory_lock(:id)'), {'id': LOCK_ID})
    try:
        yield
    finally:
        # Best-effort: if the connection has already died the lock is gone with it,
        # which is exactly the property a session-level lock is chosen for.
        try:
            await connection.execute(text('SELECT pg_advisory_unlock(:id)'), {'id': LOCK_ID})
        except Exception:
            logger.warning('advisory_lock_release_failed', lock_id=LOCK_ID)


def _upgrade(connection: Connection, url: str) -> None:
    config = alembic_config(url)
    config.attributes['connection'] = connection
    command.upgrade(config, 'head')


async def upgrade_to_head(url: str) -> None:
    """Bring the database to head, or raise.

    Alembic is synchronous, so the work runs through ``run_sync`` on the async
    connection — the same connection that holds the lock, so the lock covers the
    migration rather than merely preceding it.
    """
    from simqx.core.db import create_engine

    heads = current_heads()
    if len(heads) != 1:
        raise RuntimeError(f'expected exactly one Alembic head, found {heads}')

    engine = create_engine(normalise_url(url))
    try:
        async with engine.connect() as connection, advisory_lock(connection):
            logger.info('migrations_starting', target=heads[0])
            await connection.run_sync(_upgrade, str(normalise_url(url)))
            await connection.commit()
            logger.info('migrations_complete', target=heads[0])
    finally:
        await engine.dispose()


def upgrade_to_head_blocking(url: str) -> None:
    """Synchronous entry point, for a container entrypoint or a CLI."""
    asyncio.run(upgrade_to_head(url))


__all__ = [
    'LOCK_ID',
    'MIGRATIONS_DIR',
    'advisory_lock',
    'alembic_config',
    'current_heads',
    'upgrade_to_head',
    'upgrade_to_head_blocking',
]
