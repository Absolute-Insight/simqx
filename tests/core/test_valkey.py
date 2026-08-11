"""The Valkey client, the publisher seam, and the subscriber that must not vanish.

Two failures shape these tests. A fire-and-forget publish that nobody holds a
reference to can be collected before it reaches the wire, and a listener task
spawned the same way can be collected out from under the loop it serves — the
requirements report names the second as a defect that actually happened. Both are
tested with an explicit `gc.collect()` rather than trusted to reference counting.

No test here needs a database: the client and its two adapters are testable
against a fake server, and the end-to-end path through the configuration store
lives in `tests/core/config/test_store.py` where the database already is.
"""

import asyncio
import gc

import fakeredis
import pytest
import valkey.asyncio as valkey_async

from simqx.core.env import Env
from simqx.core.errors import ValidationFailedError
from simqx.core.valkey import Publisher, Subscriber, create_client, ping


def _env(url: str | None) -> Env:
    return Env(database_url='postgresql+psycopg://simqx@localhost/simqx', secret_key='k' * 32, valkey_url=url)


async def _next_message(subscription: object, *, attempts: int = 20) -> dict[str, object] | None:
    """Poll a subscription until a message shows up.

    The fake server queues a published message but does not treat `get_message`'s
    timeout as a block, so a single call can return `None` with the message already
    waiting. Polling keeps this a fact about the fake rather than a flaky assertion
    about our code; `Subscriber` itself consumes the blocking `listen()` iterator.
    """
    for _ in range(attempts):
        message: dict[str, object] | None = await subscription.get_message(  # type: ignore[attr-defined]
            ignore_subscribe_messages=True, timeout=0.05
        )
        if message is not None:
            return message
        await asyncio.sleep(0)
    return None


def test_no_url_configured_is_not_an_error() -> None:
    """A single-worker deployment runs without Valkey, and must not be nagged.

    `None` is the honest answer, and every caller already has to handle it: the
    revocation cache, the config store and readiness all degrade rather than fail.
    """
    assert create_client(_env(None)) is None


@pytest.mark.parametrize('url', ['valkey://localhost:6379/0', 'valkeys://localhost:6379/0', 'unix:///tmp/valkey.sock'])
def test_supported_schemes_build_a_client(url: str) -> None:
    client = create_client(_env(url))

    assert isinstance(client, valkey_async.Valkey)


@pytest.mark.parametrize('url', ['redis://localhost:6379/0', 'rediss://localhost:6379/0'])
def test_a_redis_url_still_builds_a_client(url: str) -> None:
    """The wire protocol is the same and operators have these URLs on hand.

    valkey-py parses both spellings identically, so there is nothing to translate;
    this test exists to pin that as a supported deployment input rather than an
    accident of the client library.
    """
    client = create_client(_env(url))

    assert isinstance(client, valkey_async.Valkey)


def test_an_unusable_url_fails_at_boot_naming_the_setting() -> None:
    """Loud at startup, per the argument in `core/env.py`.

    Left to the first use, a typo surfaces as a failed sign-out or a stale config
    snapshot on one worker — a fortnight of ghost reports instead of a refused boot.
    """
    with pytest.raises(ValidationFailedError, match='SIMQX_VALKEY_URL'):
        create_client(_env('postgresql://localhost/nope'))


async def test_ping_answers_false_when_the_server_is_unreachable() -> None:
    """Readiness needs a cause, not an exception it has to interpret."""

    class Unreachable:
        async def ping(self) -> bool:
            raise ConnectionError('no route to host')

    assert await ping(Unreachable()) is False  # type: ignore[arg-type]


async def test_ping_answers_true_against_a_live_server() -> None:
    client = fakeredis.FakeAsyncValkey()

    assert await ping(client) is True

    await client.aclose()


async def test_a_published_message_survives_a_collection_pass() -> None:
    """The publisher is a sync callable, so the write it notifies about is already
    committed; the publish itself is in flight. Holding the task is what makes it
    arrive.
    """
    client = fakeredis.FakeAsyncValkey()
    subscription = client.pubsub()
    await subscription.subscribe('simqx:test')

    publisher = Publisher(client)
    publisher('simqx:test')
    gc.collect()
    await publisher.drain()

    assert await _next_message(subscription) is not None

    await subscription.aclose()
    await client.aclose()


async def test_a_failing_publish_does_not_raise_or_go_unretrieved() -> None:
    """A Valkey outage must cost a stale snapshot on a peer, nothing more.

    The configuration store already refuses to fail a committed write when the
    notification fails, but an async publish fails *after* that guard returns, so
    the failure has to be absorbed here or it surfaces as an unretrieved-exception
    warning from the event loop.
    """
    unhandled: list[dict[str, object]] = []

    class Exploding:
        async def publish(self, channel: str, message: bytes) -> int:
            raise ConnectionError('valkey is down')

    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: unhandled.append(context))

    publisher = Publisher(Exploding())  # type: ignore[arg-type]
    publisher('simqx:test')
    await publisher.drain()
    gc.collect()
    await asyncio.sleep(0)

    assert unhandled == []


async def test_the_subscriber_delivers_to_its_handler() -> None:
    client = fakeredis.FakeAsyncValkey()
    received = asyncio.Event()

    subscriber = Subscriber(client)
    await subscriber.listen('simqx:test', lambda _: received.set())
    await client.publish('simqx:test', b'1')

    async with asyncio.timeout(2):
        await received.wait()

    await subscriber.stop()
    await client.aclose()


async def test_the_listener_survives_a_collection_pass() -> None:
    """The defect this exists for: a bare `create_task` listener can be collected.

    The task is the only thing keeping the subscription alive, so losing it stops
    delivery silently — every peer keeps serving a stale snapshot and nothing says
    so. The subscriber holds its own reference.
    """
    client = fakeredis.FakeAsyncValkey()
    received = asyncio.Event()

    subscriber = Subscriber(client)
    await subscriber.listen('simqx:test', lambda _: received.set())

    gc.collect()
    await asyncio.sleep(0)
    gc.collect()

    await client.publish('simqx:test', b'1')
    async with asyncio.timeout(2):
        await received.wait()

    await subscriber.stop()
    await client.aclose()


async def test_a_handler_that_raises_does_not_stop_delivery() -> None:
    """One bad notification must not deafen the worker to every later one."""
    client = fakeredis.FakeAsyncValkey()
    calls = asyncio.Queue[bytes]()

    def handler(data: bytes) -> None:
        calls.put_nowait(data)
        if calls.qsize() == 1:
            raise RuntimeError('first one explodes')

    subscriber = Subscriber(client)
    await subscriber.listen('simqx:test', handler)

    await client.publish('simqx:test', b'first')
    async with asyncio.timeout(2):
        assert await calls.get() == b'first'

    await client.publish('simqx:test', b'second')
    async with asyncio.timeout(2):
        assert await calls.get() == b'second'

    await subscriber.stop()
    await client.aclose()


async def test_stopping_is_idempotent_and_leaves_no_task_running() -> None:
    """Shutdown runs on paths that may already have stopped it."""
    client = fakeredis.FakeAsyncValkey()

    subscriber = Subscriber(client)
    await subscriber.listen('simqx:test', lambda _: None)
    await subscriber.stop()
    await subscriber.stop()

    assert subscriber.running is False

    await client.aclose()
