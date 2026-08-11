"""The configuration store: caching, invalidation, seeding, locking.

The runtime behaviour here is carried from SIM's configuration system, which
earned every one of these properties in production:

The whole table is cached as one snapshot per process, because there are hundreds
of read sites and some of them are inside streaming loops. "No snapshot" means
cold; an empty table is a legitimate warm state, so ``None`` and ``{}`` must not be
confused.

Containers are deep-copied on read, so a caller that mutates a returned list cannot
poison every later reader in the process.

A committed write invalidates the local snapshot and publishes an invalidation to
peers. A Valkey failure must never fail the write: a peer serving stale
configuration until its next write is strictly better than refusing an
administrator's save.
"""

import asyncio
from collections.abc import Callable

import msgspec
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from simqx.core.config.registry import ConfigKey, LockClass, Registry, Section
from simqx.core.config.store import INVALIDATION_CHANNEL, ConfigStore
from simqx.core.errors import ValidationFailedError


class Retention(msgspec.Struct, frozen=True):
    days: int
    enabled: bool = True


@pytest.fixture
def registry() -> Registry:
    registry = Registry()
    registry.register(ConfigKey('general.name', type=str, default='SIMQX', section=Section.GENERAL))
    registry.register(ConfigKey('general.count', type=int, default=3, section=Section.GENERAL))
    registry.register(ConfigKey('general.tags', type=list[str], default=[], section=Section.GENERAL))
    registry.register(
        ConfigKey('privacy.retention', type=Retention, default=Retention(days=30), section=Section.PRIVACY)
    )
    registry.register(
        ConfigKey('authentication.bind_password', type=str, default='', section=Section.AUTHENTICATION, secret=True)
    )
    registry.register(
        ConfigKey(
            'inference.engine',
            type=str,
            default='local',
            section=Section.INFERENCE,
            lock_class=LockClass.ENGINE_SELECTOR,
        )
    )
    return registry


@pytest.fixture
async def store(engine: AsyncEngine, registry: Registry, postgres_url: str) -> ConfigStore:
    from simqx.core.migrate import upgrade_to_head

    await upgrade_to_head(postgres_url)
    from simqx.core.db import create_session_factory

    return ConfigStore(create_session_factory(engine), registry, secret_key='k' * 32)


pytestmark = pytest.mark.postgres


async def test_unset_key_reads_its_registered_default(store: ConfigStore) -> None:
    assert await store.get('general.name') == 'SIMQX'
    assert await store.get('general.count') == 3


async def test_written_value_is_read_back(store: ConfigStore) -> None:
    await store.set('general.name', 'Acme')

    assert await store.get('general.name') == 'Acme'


async def test_values_are_validated_against_the_registry_on_write(store: ConfigStore) -> None:
    with pytest.raises(ValidationFailedError, match=r'general\.count'):
        await store.set('general.count', 'many')


async def test_unregistered_keys_cannot_be_written(store: ConfigStore) -> None:
    """The registry is the contract; an unknown key is a typo or a stale caller."""
    with pytest.raises(ValidationFailedError, match='not registered'):
        await store.set('general.nonexistent', True)


async def test_structs_round_trip_through_json(store: ConfigStore) -> None:
    await store.set('privacy.retention', Retention(days=90, enabled=False))

    value = await store.get('privacy.retention')

    assert value == Retention(days=90, enabled=False)


async def test_containers_are_copied_on_read(store: ConfigStore) -> None:
    """A caller mutating a returned list must not poison the snapshot."""
    await store.set('general.tags', ['a', 'b'])

    first = await store.get('general.tags')
    first.append('mutated')
    second = await store.get('general.tags')

    assert second == ['a', 'b']


async def test_reads_are_served_from_one_snapshot(store: ConfigStore) -> None:
    """Hundreds of read sites, some inside streaming loops: reads must not query."""
    await store.get('general.name')
    queries_before = store.query_count

    for _ in range(50):
        await store.get('general.name')
        await store.get('general.count')

    assert store.query_count == queries_before


async def test_empty_table_is_a_warm_cache_not_a_cold_one(store: ConfigStore) -> None:
    """`None` means cold; `{}` is a legitimate loaded state.

    Conflating them makes every read on a fresh installation re-query the table.
    """
    await store.get('general.name')
    first = store.query_count
    await store.get('general.name')

    assert store.query_count == first


async def test_write_invalidates_the_local_snapshot(store: ConfigStore) -> None:
    assert await store.get('general.name') == 'SIMQX'

    await store.set('general.name', 'Changed')

    assert await store.get('general.name') == 'Changed'


async def test_a_peer_is_invalidated_through_the_channel(
    engine: AsyncEngine, registry: Registry, migrated: str
) -> None:
    """Two processes, one database: a write here must be visible there.

    Without invalidation the peer serves its snapshot until it restarts, which is
    how an administrator changes a setting and half the fleet ignores it.
    """
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    published: list[str] = []

    writer = ConfigStore(factory, registry, secret_key='k' * 32, publish=published.append)
    reader = ConfigStore(factory, registry, secret_key='k' * 32)

    assert await reader.get('general.name') == 'SIMQX'
    await writer.set('general.name', 'Fleet')

    assert published == [INVALIDATION_CHANNEL]
    assert await reader.get('general.name') == 'SIMQX'  # still stale, as expected

    reader.invalidate()

    assert await reader.get('general.name') == 'Fleet'


async def test_a_failing_publisher_does_not_fail_the_write(store_factory: Callable[..., ConfigStore]) -> None:
    """Valkey down must degrade, not refuse.

    A peer serving stale configuration until its next write is far better than an
    administrator's save being rejected because a cache could not be notified.
    """

    def explode(_: str) -> None:
        raise ConnectionError('valkey is down')

    store = store_factory(publish=explode)

    await store.set('general.name', 'Written anyway')

    assert await store.get('general.name') == 'Written anyway'


async def test_secret_values_are_encrypted_at_rest(store: ConfigStore, engine: AsyncEngine) -> None:
    from sqlalchemy import text

    await store.set('authentication.bind_password', 'hunter2')

    async with engine.connect() as connection:
        stored = (
            await connection.execute(
                text("SELECT value::text FROM config_entry WHERE key = 'authentication.bind_password'")
            )
        ).scalar_one()

    assert 'hunter2' not in stored
    assert await store.get('authentication.bind_password') == 'hunter2'


async def test_export_reports_stored_truth_with_secrets_masked(store: ConfigStore) -> None:
    """Backups record what an administrator configured; secrets are not values.

    Export is deliberately not filtered by anything a host cannot run — that is the
    P8 lesson about a vetoed export turning a capacity fact into durable config on
    another machine — but a plaintext credential must not travel in a backup file.
    """
    await store.set('general.name', 'Acme')
    await store.set('authentication.bind_password', 'hunter2')

    exported = await store.export_all()

    assert exported['general.name'] == 'Acme'
    assert exported['authentication.bind_password'] == '<secret>'


async def test_import_upserts_and_names_what_it_skipped(store: ConfigStore) -> None:
    result = await store.import_all({'general.name': 'Restored', 'general.unknown': 1, 'general.count': 'nope'})

    assert await store.get('general.name') == 'Restored'
    assert sorted(result.skipped) == ['general.count', 'general.unknown']
    assert result.applied == ['general.name']


async def test_seeding_inserts_only_missing_keys(store: ConfigStore) -> None:
    """Database values always win; seeding fills gaps."""
    await store.set('general.name', 'Existing')

    inserted = await store.seed()

    assert 'general.name' not in inserted
    assert 'general.count' in inserted
    assert await store.get('general.name') == 'Existing'


async def test_concurrent_seeding_does_not_crash_a_starting_worker(
    engine: AsyncEngine, registry: Registry, migrated: str
) -> None:
    """Every worker seeds at startup; the loser must report zero, not fail."""
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    stores = [ConfigStore(factory, registry, secret_key='k' * 32) for _ in range(4)]

    results = await asyncio.gather(*(store.seed() for store in stores), return_exceptions=True)

    assert [r for r in results if isinstance(r, BaseException)] == []

    seeded = [r for r in results if not isinstance(r, BaseException)]
    total = sum(len(r) for r in seeded)
    assert total == len(registry)


async def test_locked_update_serialises_read_modify_write(store: ConfigStore) -> None:
    """Two administrators editing one key must not lose an edit."""

    async def increment() -> None:
        async with store.locked_update('general.count') as (current, write):
            await asyncio.sleep(0.02)  # widen the window a naive implementation loses in
            write(current + 1)

    await store.set('general.count', 0)
    await asyncio.gather(increment(), increment(), increment())

    assert await store.get('general.count') == 3


async def test_locked_update_discards_the_write_when_the_block_raises(store: ConfigStore) -> None:
    await store.set('general.count', 7)

    async def change_mind() -> None:
        async with store.locked_update('general.count') as (current, write):
            write(current + 1)
            raise RuntimeError('changed my mind')

    with pytest.raises(RuntimeError):
        await change_mind()

    assert await store.get('general.count') == 7


async def test_namespace_read_returns_the_whole_subtree(store: ConfigStore) -> None:
    await store.set('general.name', 'Acme')

    namespace = await store.get_namespace('general')

    assert namespace == {'general.name': 'Acme', 'general.count': 3, 'general.tags': []}
