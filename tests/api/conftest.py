"""Fixtures for HTTP-level tests."""

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest.fixture
async def migrated(postgres_url: str, engine: AsyncEngine) -> str:
    """An empty database brought to head."""
    from simqx.core.migrate import upgrade_to_head

    await upgrade_to_head(postgres_url)
    return postgres_url
