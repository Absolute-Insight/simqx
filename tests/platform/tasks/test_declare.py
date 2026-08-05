"""Declaring background work, so a queued message has a contract.

The convention mirrors the audit catalog P1 built: a name is declared once, with the
shape of what it carries, and sending something undeclared raises rather than
producing a message no consumer understands. The reason is the same in both places
— a queue is a boundary between a process that exists now and one that starts
later, possibly running different code — and the failure it prevents is a worker
receiving a payload it cannot read and retrying it until it gives up.

Payloads cross the wire as plain builtins and arrive at the handler as the declared
struct. Nothing is pickled: a queue that can carry arbitrary objects is a way to run
arbitrary code, which §2 rules out at every privilege level.
"""

import re

import msgspec
import pytest
from taskiq import InMemoryBroker

from simqx.core.errors import ValidationFailedError
from simqx.platform.tasks.declare import DEFAULT_RETRIES, TaskRegistry


class Delivery(msgspec.Struct, frozen=True):
    endpoint: str
    attempt: int = 1


class Other(msgspec.Struct, frozen=True):
    unrelated: str


@pytest.fixture
async def broker() -> InMemoryBroker:
    """An in-memory broker that runs each task inline.

    `await_inplace` is a test setting, not the product's: sending is fire-and-forget,
    so by default this broker schedules the handler and returns, and a test would
    have to sleep to observe it. Running inline makes the round-trip deterministic
    without pretending `send` waits.
    """
    started = InMemoryBroker(await_inplace=True)
    await started.startup()
    return started


async def test_a_declared_task_round_trips_with_its_payload_typed(broker: InMemoryBroker) -> None:
    received: list[Delivery] = []

    registry = TaskRegistry(broker)
    task = registry.declare('webhook.deliver', Delivery, received.append)

    await task.send(Delivery(endpoint='https://hooks.internal/x', attempt=2))

    assert received == [Delivery(endpoint='https://hooks.internal/x', attempt=2)]
    assert isinstance(received[0], Delivery), 'the handler must receive the struct, not the builtins it travelled as'


async def test_an_undeclared_name_cannot_be_reached(broker: InMemoryBroker) -> None:
    registry = TaskRegistry(broker)

    with pytest.raises(KeyError, match=re.escape('webhook.deliver')):
        registry.get('webhook.deliver')


async def test_a_name_cannot_be_declared_twice(broker: InMemoryBroker) -> None:
    """Two declarations mean two handlers and no way to know which one ran."""
    registry = TaskRegistry(broker)
    registry.declare('webhook.deliver', Delivery, lambda _: None)

    with pytest.raises(ValidationFailedError, match='already declared'):
        registry.declare('webhook.deliver', Delivery, lambda _: None)


@pytest.mark.parametrize('name', ['Webhook.Deliver', 'webhook deliver', 'webhook', 'webhook..deliver', '', 'a.b.'])
async def test_a_name_must_be_dotted_and_lower_case(broker: InMemoryBroker, name: str) -> None:
    """The same shape configuration keys use, for the same reason: names get grouped,
    logged and searched, and one spelling per name is what makes that possible.
    """
    registry = TaskRegistry(broker)

    with pytest.raises(ValidationFailedError):
        registry.declare(name, Delivery, lambda _: None)


async def test_the_wrong_payload_type_is_refused_before_anything_is_queued(broker: InMemoryBroker) -> None:
    """Caught at the call site, where the stack trace names the caller.

    Left to the consumer, this is a message that fails, retries, fails again and
    lands in a dead-letter surface for someone to read backwards.
    """
    ran: list[object] = []

    registry = TaskRegistry(broker)
    task = registry.declare('webhook.deliver', Delivery, ran.append)

    with pytest.raises(ValidationFailedError, match='Delivery'):
        await task.send(Other(unrelated='nope'))  # type: ignore[arg-type]

    assert ran == []


async def test_a_payload_travels_as_builtins(broker: InMemoryBroker) -> None:
    """Asserted so nobody 'optimises' this into pickling a struct (§2)."""
    seen: list[object] = []

    registry = TaskRegistry(broker)
    task = registry.declare('webhook.deliver', Delivery, lambda payload: seen.append(msgspec.to_builtins(payload)))

    await task.send(Delivery(endpoint='https://hooks.internal/x'))

    assert seen == [{'endpoint': 'https://hooks.internal/x', 'attempt': 1}]


async def test_retries_are_declared_with_the_task(broker: InMemoryBroker) -> None:
    registry = TaskRegistry(broker)

    default = registry.declare('webhook.deliver', Delivery, lambda _: None)
    patient = registry.declare('graph.project', Delivery, lambda _: None, retries=7)

    assert default.retries == DEFAULT_RETRIES
    assert patient.retries == 7
    assert patient.labels['max_retries'] == 7
    assert patient.labels['retry_on_error'] is True


async def test_declared_names_are_reportable(broker: InMemoryBroker) -> None:
    """A sysadmin surface in P2 lists what a deployment can run; this is that list."""
    registry = TaskRegistry(broker)
    registry.declare('webhook.deliver', Delivery, lambda _: None)
    registry.declare('graph.project', Delivery, lambda _: None)

    assert registry.names == frozenset({'webhook.deliver', 'graph.project'})


async def test_a_handler_may_be_asynchronous(broker: InMemoryBroker) -> None:
    """Most will be: they touch the database, the store, or an HTTP endpoint."""
    received: list[Delivery] = []

    async def handler(payload: Delivery) -> None:
        received.append(payload)

    registry = TaskRegistry(broker)
    task = registry.declare('webhook.deliver', Delivery, handler)

    await task.send(Delivery(endpoint='https://hooks.internal/x'))

    assert received == [Delivery(endpoint='https://hooks.internal/x')]
