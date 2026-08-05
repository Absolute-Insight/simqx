"""Publishing: one call, several sinks, and no way for a sink to break the caller.

The publisher's contract is narrow and the isolation is the whole of it. An event is a
side effect of something that already happened — an account was created, a setting was
written — so a sink that cannot deliver must not undo it. A webhook endpoint that is down,
an audit table briefly unreachable: both are gaps to log, not failures to propagate.

What is *not* fire-and-forget is the outbox, from Task 2.4: a projectable event goes into
the publishing transaction, because a projection that misses an event is silently wrong
until somebody rebuilds it. This task builds the seam and asserts nothing routes through
it yet.
"""

import re
import uuid

import pytest

from simqx.core.errors import ValidationFailedError
from simqx.platform.events.envelope import Actor, Envelope, Subject
from simqx.platform.events.publisher import EventBus


class Recorder:
    """A sink that remembers, standing in for the audit table and for a webhook."""

    def __init__(self, name: str = 'recorder') -> None:
        self.name = name
        self.delivered: list[Envelope] = []

    async def deliver(self, envelope: Envelope) -> None:
        self.delivered.append(envelope)


class Broken:
    def __init__(self, name: str = 'broken') -> None:
        self.name = name
        self.attempts = 0

    async def deliver(self, envelope: Envelope) -> None:
        self.attempts += 1
        raise ConnectionError('endpoint refused the connection')


async def test_publishing_reaches_every_sink() -> None:
    first, second = Recorder('first'), Recorder('second')
    bus = EventBus(sinks=[first, second], instance='web-1')

    await bus.publish('account.created', data={'role': 'user', 'state': 'active'})

    assert [envelope.name for envelope in first.delivered] == ['account.created']
    assert [envelope.name for envelope in second.delivered] == ['account.created']


async def test_a_failing_sink_does_not_break_the_publisher() -> None:
    """The account was already created. A webhook being down cannot un-create it."""
    broken, working = Broken(), Recorder()
    bus = EventBus(sinks=[broken, working], instance='web-1')

    await bus.publish('account.created', data={'role': 'user', 'state': 'active'})

    assert broken.attempts == 1
    assert len(working.delivered) == 1, 'a sink after the failing one must still be reached'


async def test_an_undeclared_event_is_refused_before_any_sink_is_touched() -> None:
    """The catalog is the contract, and this is where breaking it is cheapest to notice."""
    recorder = Recorder()
    bus = EventBus(sinks=[recorder], instance='web-1')

    with pytest.raises(ValidationFailedError, match=re.escape('account.invented')):
        await bus.publish('account.invented')

    assert recorder.delivered == []


async def test_the_actor_and_subject_travel_reduced() -> None:
    recorder = Recorder()
    bus = EventBus(sinks=[recorder], instance='web-1')
    account_id = uuid.uuid4()

    await bus.publish(
        'account.role_changed',
        actor=Actor(id=account_id, label='admin@example.com', role='sysadmin'),
        subject=Subject(type='account', id=str(account_id)),
        data={'from_role': 'user', 'to_role': 'subadmin'},
    )

    delivered = recorder.delivered[0]
    assert delivered.actor == {
        'id': str(account_id),
        'label': 'admin@example.com',
        'role': 'sysadmin',
        'type': 'account',
    }
    assert delivered.subject == {'type': 'account', 'id': str(account_id)}


async def test_the_published_envelope_is_returned_for_the_caller_to_use() -> None:
    """Task 2.4 needs the envelope it just published, to write an outbox row from."""
    bus = EventBus(sinks=[], instance='web-1')

    envelope = await bus.publish('account.created', data={'role': 'user', 'state': 'active'})

    assert isinstance(envelope, Envelope)
    assert envelope.instance == 'web-1'


async def test_a_bus_with_no_sinks_is_valid() -> None:
    """A deployment may configure none, and publishing must stay a no-op rather than a crash."""
    bus = EventBus(sinks=[], instance='web-1')

    await bus.publish('system.started', data={'workers': 4, 'migrated': True})


async def test_sinks_can_be_registered_after_construction() -> None:
    """Domains arrive later than the container does; P2's own webhook sink is one of them."""
    bus = EventBus(sinks=[], instance='web-1')
    recorder = Recorder()

    bus.add_sink(recorder)
    await bus.publish('system.started', data={'workers': 1, 'migrated': False})

    assert len(recorder.delivered) == 1
