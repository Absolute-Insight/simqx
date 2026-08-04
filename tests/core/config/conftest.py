"""Fixtures for the configuration store tests."""

from collections.abc import Callable

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from simqx.core.config.registry import Registry
from simqx.core.config.store import ConfigStore


@pytest.fixture
async def migrated(postgres_url: str, engine: AsyncEngine) -> str:
    """An empty database brought to head.

    Requested by any test that builds a store itself rather than taking the `store`
    fixture; without it the store queries a table that no migration has created.
    """
    from simqx.core.migrate import upgrade_to_head

    await upgrade_to_head(postgres_url)
    return postgres_url


@pytest.fixture
async def store_factory(engine: AsyncEngine, registry: Registry, postgres_url: str) -> Callable[..., ConfigStore]:
    """Build a store over a migrated test database, overriding any argument.

    Used by tests that need a deliberately broken collaborator — a publisher that
    raises, for instance — without reaching into an already-built store.
    """
    from simqx.core.db import create_session_factory
    from simqx.core.migrate import upgrade_to_head

    await upgrade_to_head(postgres_url)
    factory = create_session_factory(engine)

    def build(**overrides: object) -> ConfigStore:
        kwargs: dict[str, object] = {'secret_key': 'k' * 32}
        kwargs.update(overrides)
        return ConfigStore(factory, registry, **kwargs)  # type: ignore[arg-type]

    return build
