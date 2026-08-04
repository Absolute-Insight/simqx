"""How the container assembles the shared collaborators P2 adds.

Nothing here touches a database. The engine is built lazily and does not connect,
the configuration store is constructible without a table, and the Valkey client
does not dial until something asks it to — so the wiring is testable on its own,
which is the point of assembling it in one place.
"""

import asyncio

import fakeredis
import httpx
import valkey.asyncio as valkey_async

from simqx.core.config.store import INVALIDATION_CHANNEL
from simqx.core.container import build_container
from simqx.core.env import Env
from simqx.core.security.netloc import Classifier
from simqx.core.valkey import Publisher, Subscriber


def _env(valkey_url: str | None = None) -> Env:
    return Env(
        database_url='postgresql+psycopg://simqx@localhost/simqx',
        secret_key='k' * 32,
        valkey_url=valkey_url,
    )


def test_without_a_valkey_url_the_shared_store_is_absent_rather_than_broken() -> None:
    """A single-worker deployment is a supported shape, not a misconfiguration."""
    container = build_container(_env())

    assert container.valkey is None
    assert container.publisher is None
    assert container.invalidation is None


def test_with_a_valkey_url_the_client_and_both_adapters_are_built() -> None:
    container = build_container(_env('valkey://localhost:6379/0'))

    assert isinstance(container.valkey, valkey_async.Valkey)
    assert isinstance(container.publisher, Publisher)
    assert isinstance(container.invalidation, Subscriber)


def test_the_http_client_is_shared_rather_than_per_caller() -> None:
    """One pool per process (P0 §4), which is only true if everyone gets this one."""
    container = build_container(_env())

    assert isinstance(container.http, httpx.AsyncClient)
    assert container.http is container.http


def test_the_endpoint_classifier_is_shared_so_its_cache_is_worth_having() -> None:
    container = build_container(_env())

    assert isinstance(container.endpoints, Classifier)
    assert container.endpoints is container.endpoints


def test_the_config_store_gets_a_publisher_only_when_there_are_peers_to_tell() -> None:
    """The store's notification seam, wired at last: P1 left it taking a callable
    and nothing supplied one, so a config write on one worker never reached another.
    """
    assert build_container(_env()).config.notifies_peers is False
    assert build_container(_env('valkey://localhost:6379/0')).config.notifies_peers is True


async def test_a_peer_notification_invalidates_the_local_snapshot() -> None:
    """The end of the round trip: a write elsewhere drops this worker's snapshot.

    A spy stands in for the store so the assertion is about the wiring rather than
    about the store's internals; the store's own invalidation is tested next to the
    database, where its snapshot is real.
    """

    arrived = asyncio.Event()

    class SpyStore:
        def __init__(self) -> None:
            self.invalidations = 0

        def invalidate(self) -> None:
            self.invalidations += 1
            arrived.set()

    container = build_container(_env('valkey://localhost:6379/0'))
    spy = SpyStore()
    container.__dict__['valkey'] = fakeredis.FakeAsyncValkey()
    container.__dict__['config'] = spy

    await container.start_subscriptions()
    await container.valkey.publish(INVALIDATION_CHANNEL, b'1')  # type: ignore[union-attr]

    async with asyncio.timeout(2):
        await arrived.wait()

    assert spy.invalidations == 1

    await container.stop()


async def test_stop_closes_only_what_was_built() -> None:
    """Shutdown must not construct a client in order to close it."""
    container = build_container(_env())

    await container.stop()

    assert 'http' not in container.__dict__
    assert 'valkey' not in container.__dict__


async def test_stop_closes_the_http_client_that_was_built() -> None:
    container = build_container(_env())
    client = container.http

    await container.stop()

    assert client.is_closed is True


async def test_stop_is_safe_to_call_twice() -> None:
    container = build_container(_env())
    _ = container.http

    await container.stop()
    await container.stop()
