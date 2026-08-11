"""The shared-state client: one connection pool per process, and two adapters.

Valkey rather than Redis, per `ENGINEERING.md` §3 and §4. `valkey-py` accepts both
`valkey://` and `redis://` spellings and parses them identically, so nothing here
translates schemes; what it does do is refuse an unusable URL at boot, where a
typo costs five minutes, instead of at first use, where it costs a stale snapshot
on one worker and no error anywhere.

The two adapters exist because the shared state is reached from both directions.
`Publisher` is the sync fire-and-forget callable the configuration store holds,
and `Subscriber` is the listener on the other side of it. Both keep a strong
reference to their own tasks: a task nobody holds can be collected before it
finishes, which for the publisher means a notification that never lands and for
the subscriber means a worker that silently stops hearing them. Neither reference
is a module global — the client and both adapters live on the container, so tests
build their own and free-threading has nothing shared to trip over (§4).
"""

import asyncio
import contextlib
from collections.abc import Callable
from typing import Final

import valkey.asyncio as valkey_async

from simqx.core.env import ENV_PREFIX, Env
from simqx.core.errors import ValidationFailedError
from simqx.core.logging import get_logger

logger = get_logger(__name__)

#: Connection ceiling per process. Shared state is touched on nearly every
#: request — a revocation read, a rate-limit counter — so the pool is sized for
#: concurrency rather than for a background chore.
MAX_CONNECTIONS: Final = 32

#: What a notification carries. The channel name is the whole message: every
#: subscriber re-reads from the durable store rather than trusting a payload,
#: which is what keeps a lost or duplicated message harmless.
NOTIFICATION: Final = b'1'


def create_client(env: Env) -> valkey_async.Valkey | None:
    """Build the process client, or `None` when no shared store is configured.

    `None` is a supported deployment, not a degraded one: a single worker keeps its
    state in process and the database, and `Env` already refuses more than one
    worker without a URL. Every consumer handles the `None` case explicitly.
    """
    if env.valkey_url is None:
        return None

    try:
        client: valkey_async.Valkey = valkey_async.Valkey.from_url(
            env.valkey_url,
            max_connections=MAX_CONNECTIONS,
            decode_responses=False,
        )
        return client
    except (ValueError, TypeError) as exc:
        raise ValidationFailedError(f'{ENV_PREFIX}VALKEY_URL is not a usable Valkey URL: {exc}') from exc


def resp_url(url: str) -> str:
    """The same endpoint, spelled for a client that only knows the `redis://` schemes.

    Not cosmetic. The queue tier is built on `taskiq-redis`, which is built on
    redis-py, and redis-py refuses a `valkey://` URL outright rather than treating it
    as an alias — the mirror image of valkey-py, which accepts both. So one setting
    holds the spelling this product uses and this translates it at the one boundary
    that needs the other, instead of asking operators to configure two URLs for one
    server.
    """
    for valkey_scheme, redis_scheme in (('valkeys://', 'rediss://'), ('valkey://', 'redis://')):
        if url.startswith(valkey_scheme):
            return redis_scheme + url[len(valkey_scheme) :]

    if url.startswith(('redis://', 'rediss://', 'unix://')):
        return url

    raise ValidationFailedError(f'{ENV_PREFIX}VALKEY_URL has a scheme no client here can use: {url.split(":")[0]}')


async def ping(client: valkey_async.Valkey) -> bool:
    """Whether the store answers. A cause for readiness, not an exception to catch.

    Readiness reports *why* it is not ready, so it needs a verdict it can put in a
    response body; an exception here would only be translated into one anyway.
    """
    try:
        return bool(await client.ping())
    except Exception:
        logger.warning('valkey_ping_failed')
        return False


class Publisher:
    """Adapts an async publish to the sync callable the configuration store holds.

    The store calls this after its write has committed, so the publish is already
    racing the response — it must never block the request and must never fail it.
    What it must not do either is disappear: the task is held until it finishes, and
    its failure is absorbed here, because by the time it runs the store's own guard
    has already returned and an unretrieved exception would surface as event-loop
    noise instead of a warning anybody can read.
    """

    def __init__(self, client: valkey_async.Valkey) -> None:
        self._client = client
        self._pending: set[asyncio.Task[None]] = set()

    def __call__(self, channel: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Called from outside a loop — a synchronous management script. The
            # store treats a raising publisher as a peer that will catch up.
            logger.warning('valkey_publish_without_loop', channel=channel)
            return

        task = loop.create_task(self._publish(channel))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _publish(self, channel: str) -> None:
        try:
            await self._client.publish(channel, NOTIFICATION)
        except Exception:
            # A peer serving stale configuration until its next read is strictly
            # better than a committed write reported as a failure.
            logger.warning('valkey_publish_failed', channel=channel)

    async def drain(self) -> None:
        """Wait for in-flight notifications. Called on shutdown, and by tests.

        Without this, stopping a worker mid-notification drops it, and every peer
        keeps a stale snapshot until its next write.
        """
        while self._pending:
            await asyncio.gather(*tuple(self._pending), return_exceptions=True)


class Subscriber:
    """A single listener task per channel, owned rather than fired and forgotten."""

    def __init__(self, client: valkey_async.Valkey) -> None:
        self._client = client
        self._pubsub: valkey_async.client.PubSub | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def listen(self, channel: str, handler: Callable[[bytes], None]) -> None:
        """Subscribe and start delivering. Idempotent per subscriber instance."""
        if self.running:
            return

        pubsub = self._client.pubsub()
        await pubsub.subscribe(channel)
        self._pubsub = pubsub
        # Held on the instance: a bare `create_task` reference is the loop's alone,
        # and the loop drops it — the listener is then collected and delivery stops
        # with nothing logged. The requirements report records this happening.
        #
        # The subscription is passed in rather than read back off `self`, so the
        # coroutine cannot be reached in a state where it is not yet set.
        self._task = asyncio.get_running_loop().create_task(self._deliver(pubsub, channel, handler))

    async def _deliver(
        self,
        pubsub: valkey_async.client.PubSub,
        channel: str,
        handler: Callable[[bytes], None],
    ) -> None:
        try:
            async for message in pubsub.listen():
                if message.get('type') != 'message':
                    continue
                try:
                    handler(message.get('data') or b'')
                except Exception:
                    # One bad notification must not deafen this worker to every
                    # later one; the handler's own failure is its business.
                    logger.warning('valkey_handler_failed', channel=channel)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.error('valkey_subscription_lost', channel=channel)

    async def stop(self) -> None:
        """Stop listening. Safe to call more than once, and on a never-started one."""
        if self._task is not None:
            self._task.cancel()
            # Both, deliberately: `CancelledError` is the expected outcome and is not
            # an `Exception` subclass, and a listener that failed on its way down has
            # nothing left to report.
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

        if self._pubsub is not None:
            try:
                await self._pubsub.aclose()
            except Exception:
                logger.warning('valkey_subscription_close_failed')
            self._pubsub = None


__all__ = ['MAX_CONNECTIONS', 'NOTIFICATION', 'Publisher', 'Subscriber', 'create_client', 'ping', 'resp_url']
