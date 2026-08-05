"""Which broker a deployment gets, and how its URL reaches a client that refuses it.

Two things are being pinned here. A deployment with no shared store gets an
in-process broker rather than an error, because a single worker with no Valkey is a
supported shape — and one that would otherwise have to be discovered by a crash at
the first background job.

And the scheme translation, which is not cosmetic: `taskiq-redis` is built on
redis-py, and redis-py refuses a `valkey://` URL outright. The setting holds one
spelling and the queue needs another, so something has to translate, and the test
for it is what stops that being rediscovered at deployment time.
"""

import pytest
from taskiq import AsyncBroker, InMemoryBroker, SimpleRetryMiddleware
from taskiq_redis import RedisStreamBroker

from simqx.core.env import Env
from simqx.core.errors import ValidationFailedError
from simqx.core.valkey import resp_url
from simqx.platform.tasks.broker import CONSUMER_GROUP, QUEUE_NAME, build_broker


def _env(valkey_url: str | None = None) -> Env:
    return Env(
        database_url='postgresql+psycopg://simqx@localhost/simqx',
        secret_key='k' * 32,
        valkey_url=valkey_url,
    )


@pytest.mark.parametrize(
    ('given', 'expected'),
    [
        ('valkey://localhost:6379/0', 'redis://localhost:6379/0'),
        ('valkeys://localhost:6379/0', 'rediss://localhost:6379/0'),
        ('redis://localhost:6379/0', 'redis://localhost:6379/0'),
        ('rediss://localhost:6379/0', 'rediss://localhost:6379/0'),
        ('unix:///run/valkey.sock', 'unix:///run/valkey.sock'),
        ('valkey://user:pw@host:6380/3', 'redis://user:pw@host:6380/3'),
    ],
)
def test_the_url_is_respelled_for_a_client_that_only_knows_redis_schemes(given: str, expected: str) -> None:
    assert resp_url(given) == expected


def test_an_unusable_scheme_is_refused_rather_than_passed_through() -> None:
    with pytest.raises(ValidationFailedError, match='SIMQX_VALKEY_URL'):
        resp_url('postgresql://localhost/simqx')


def test_without_a_shared_store_the_broker_runs_in_process() -> None:
    """A single worker is a supported deployment, so this is degradation, not failure.

    What it is not is durable: an in-process broker runs the task in the process that
    sent it, so a crash loses it. That is the same trade the configuration store
    makes without a shared store, and `Env` already refuses more than one worker.
    """
    broker = build_broker(_env())

    assert isinstance(broker, InMemoryBroker)


def test_with_a_shared_store_the_broker_is_stream_backed() -> None:
    """Streams rather than a list, because a list has no acknowledgement.

    A worker killed mid-task must leave its message redeliverable; a list broker pops
    the message and loses it with the process, which P4's streaming persistence
    cannot tolerate.
    """
    broker = build_broker(_env('valkey://localhost:6379/0'))

    assert isinstance(broker, RedisStreamBroker)


def test_the_queue_and_group_are_named_for_this_product() -> None:
    """The library defaults are generic, and a shared Valkey is a shared namespace."""
    assert QUEUE_NAME.startswith('simqx')
    assert CONSUMER_GROUP.startswith('simqx')


def test_retries_are_configured_rather_than_left_to_each_call_site() -> None:
    broker = build_broker(_env('valkey://localhost:6379/0'))

    assert any(isinstance(middleware, SimpleRetryMiddleware) for middleware in broker.middlewares)


def test_each_container_gets_its_own_broker() -> None:
    """§4: no module-global broker. Two brokers in one process must be independent."""
    first = build_broker(_env('valkey://localhost:6379/0'))
    second = build_broker(_env('valkey://localhost:6379/0'))

    assert first is not second
    assert isinstance(first, AsyncBroker)
