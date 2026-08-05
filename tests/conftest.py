"""Shared fixtures.

The database fixtures deliberately use a real PostgreSQL instance rather than
SQLite. P1's central invariant — that the *database*, not application code, refuses
a second sysadmin — cannot be tested against a backend with different constraint
semantics, and neither can advisory locks, partial indexes or `ON CONFLICT`
behaviour. Tests that need it carry the `postgres` marker and are skipped when
Docker is unavailable, so an ordinary `pytest` run stays fast and offline.
"""

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

POSTGRES_IMAGE = 'pgvector/pgvector:pg17'

#: Point the database tests at a PostgreSQL you already have, instead of starting one.
#:
#: **Every table in that database is dropped between tests.** Give it a database that
#: exists for this and nothing else.
#:
#: The escape hatch exists because Docker is not always available where the code is —
#: a sandbox without a daemon, a CI runner that provides PostgreSQL as a service, a
#: developer who already runs one locally — and the alternative is a suite that skips
#: 180 tests and reports itself green.
DATABASE_URL_VAR = 'SIMQX_TEST_DATABASE_URL'


@pytest.fixture(scope='session')
def postgres_url() -> Iterator[str]:
    """A throwaway PostgreSQL instance for the session.

    Note for anyone writing a database test: take the URL from *this* fixture, not
    from ``str(engine.url)``. SQLAlchemy renders a URL with the password masked as
    ``***``, so a test that stringifies an engine's URL and reconnects with it
    fails authentication — and reports it as whatever error the code under test
    raises, which is a confusing way to spend an afternoon.
    """
    provided = os.environ.get(DATABASE_URL_VAR, '').strip()
    if provided:
        yield provided
        return

    docker = pytest.importorskip('docker', reason='docker SDK is required for database tests')
    try:
        docker.from_env().ping()
    except Exception as exc:
        pytest.skip(f'Docker is unavailable: {exc}')

    try:
        from testcontainers.community.postgres import PostgresContainer
    except ImportError:  # older testcontainers layout
        from testcontainers.postgres import PostgresContainer

    with PostgresContainer(POSTGRES_IMAGE, driver='psycopg') as container:
        yield container.get_connection_url()


@pytest.fixture
async def engine(postgres_url: str) -> AsyncIterator[AsyncEngine]:
    """An engine on an empty database, disposed after each test."""
    from simqx.core.db import create_engine, drop_everything

    engine = create_engine(postgres_url)
    try:
        await drop_everything(engine)
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    async with factory() as session:
        yield session
