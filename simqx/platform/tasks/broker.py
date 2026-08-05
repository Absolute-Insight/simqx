"""The queue itself: which broker a deployment gets, and how it is configured.

**Streams, not a list.** A list broker pops a message and holds it in the worker's
memory, so a worker killed mid-task takes the message with it. A stream with a
consumer group leaves the message pending and redeliverable, which is what P4's
cancel-shielded persistence and P2's outbox relay both assume. Durability here is
not a nicety; it is the reason the outbox pattern is worth having at all.

**In-process when there is no shared store.** A single-worker deployment with no
Valkey runs its background work in the process that queued it. That is real
degradation — a crash loses the job — and it is the same trade the configuration
store makes, bounded by `Env` refusing more than one worker without a shared store.

The broker is built per container, never at module scope (§4), with the one exception
the worker entrypoint documents: a CLI needs an importable object, exactly as the
ASGI server does.
"""

from typing import Final

from taskiq import AsyncBroker, InMemoryBroker, SimpleRetryMiddleware
from taskiq_redis import RedisAsyncResultBackend, RedisStreamBroker

from simqx.core.env import Env
from simqx.core.valkey import resp_url

#: How many times a failing task is retried before it is left alone. Deliberately
#: small: the retries worth having are for a blip, and a task that fails four times
#: needs a person, not a fifth attempt.
DEFAULT_RETRIES: Final = 3

#: Named for this product rather than left at the library's generic default: a
#: Valkey instance is a shared namespace, and two products with the same stream name
#: silently consume each other's work.
QUEUE_NAME: Final = 'simqx:tasks'
CONSUMER_GROUP: Final = 'simqx:workers'

#: How long a claimed-but-unacknowledged message waits before another consumer may
#: take it. This is the redelivery window after a worker dies, so it wants to be long
#: enough that a slow task is not run twice and short enough that a dead worker's
#: queue does not sit idle.
IDLE_TIMEOUT_MS: Final = 600_000

#: Results are kept only long enough for a caller that is waiting to collect one.
#: A queue is not a database, and an unbounded result set is a memory leak with a
#: retention policy nobody wrote.
RESULT_TTL_SECONDS: Final = 3600


def build_broker(env: Env) -> AsyncBroker:
    """The broker for this deployment."""
    if env.valkey_url is None:
        return InMemoryBroker()

    url = resp_url(env.valkey_url)
    broker = RedisStreamBroker(
        url=url,
        queue_name=QUEUE_NAME,
        consumer_group_name=CONSUMER_GROUP,
        idle_timeout=IDLE_TIMEOUT_MS,
    ).with_result_backend(
        RedisAsyncResultBackend(redis_url=url, result_ex_time=RESULT_TTL_SECONDS),
    )
    broker.add_middlewares(SimpleRetryMiddleware(default_retry_count=DEFAULT_RETRIES))
    return broker


__all__ = [
    'CONSUMER_GROUP',
    'DEFAULT_RETRIES',
    'IDLE_TIMEOUT_MS',
    'QUEUE_NAME',
    'RESULT_TTL_SECONDS',
    'build_broker',
]
