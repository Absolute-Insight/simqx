"""Who a webhook endpoint hears about, and how delivery leaves the request.

Two rules decide delivery, and the second is the subtle one.

**Filters** select events by name. **Targeting** narrows an endpoint to particular people:
an endpoint told "these accounts" hears only about events concerning them, and an event that
concerns nobody — the deployment started, the schema migrated — reaches only untargeted
endpoints. The alternative reading, where an unmatched event goes to everyone, quietly turns
"tell me about these users" into "tell me about everything".

Delivery is queued rather than awaited. An administrator's endpoint is the one sink that can
be arbitrarily slow, and the caller here is a request that has already done its work.
"""

import uuid
from typing import Any

import pytest

from simqx.platform.events.envelope import Actor, Subject, build
from simqx.platform.events.webhooks import Delivery, WebhookSink, concerned_accounts


class FakeEndpoint:
    """Stands in for a row, with the two properties delivery reads."""

    def __init__(
        self,
        *,
        patterns: tuple[str, ...],
        accounts: tuple[uuid.UUID, ...] = (),
        groups: tuple[uuid.UUID, ...] = (),
        url: str = 'https://hooks.internal/x',
        label: str = 'endpoint',
    ) -> None:
        self.id = uuid.uuid4()
        self.label = label
        self.url = url
        self.patterns = patterns
        self.account_ids = accounts
        self.group_ids = groups

    @property
    def is_targeted(self) -> bool:
        return bool(self.account_ids or self.group_ids)


class FakeQueue:
    def __init__(self) -> None:
        self.sent: list[Delivery] = []

    async def send(self, payload: Delivery) -> str:
        self.sent.append(payload)
        return str(uuid.uuid4())


def _sink(endpoints: list[Any], *, members: dict[uuid.UUID, set[uuid.UUID]] | None = None) -> tuple[Any, FakeQueue]:
    queue = FakeQueue()
    memberships = members or {}

    async def load() -> list[Any]:
        return endpoints

    async def accounts_in(group_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        found: set[uuid.UUID] = set()
        for group_id in group_ids:
            found |= memberships.get(group_id, set())
        return found

    return WebhookSink(load_endpoints=load, accounts_in_groups=accounts_in, queue=queue.send), queue


def _envelope(name: str = 'account.created', **kwargs: Any) -> Any:
    data = kwargs.pop('data', {'role': 'user', 'state': 'active'})
    return build(name, instance='web-1', data=data, **kwargs)


# -- what an event concerns ----------------------------------------------------


def test_an_event_concerns_its_actor_and_its_subject() -> None:
    actor_id, subject_id = uuid.uuid4(), uuid.uuid4()

    concerned = concerned_accounts(
        _envelope(actor=Actor(id=actor_id, label='a@example.com'), subject=Subject(type='account', id=str(subject_id)))
    )

    assert concerned == {actor_id, subject_id}


def test_a_subject_that_is_not_an_account_does_not_add_one() -> None:
    """A group's identifier is not a person's, and treating it as one would deliver a
    group event to an endpoint targeting an unrelated account with a colliding id.
    """
    group_id = uuid.uuid4()

    concerned = concerned_accounts(
        _envelope('group.created', data={'has_permissions': True}, subject=Subject(type='group', id=str(group_id)))
    )

    assert concerned == set()


def test_an_event_with_neither_concerns_nobody() -> None:
    assert concerned_accounts(_envelope('system.started', data={'workers': 1, 'migrated': True})) == set()


# -- delivery ------------------------------------------------------------------


async def test_a_matching_untargeted_endpoint_is_queued() -> None:
    endpoint = FakeEndpoint(patterns=('account.*',))
    sink, queue = _sink([endpoint])

    await sink.deliver(_envelope())

    assert [sent.url for sent in queue.sent] == ['https://hooks.internal/x']


async def test_an_endpoint_whose_filters_do_not_match_is_not_queued() -> None:
    endpoint = FakeEndpoint(patterns=('auth.*',))
    sink, queue = _sink([endpoint])

    await sink.deliver(_envelope())

    assert queue.sent == []


async def test_a_targeted_endpoint_hears_about_its_own_accounts() -> None:
    account_id = uuid.uuid4()
    endpoint = FakeEndpoint(patterns=('account.*',), accounts=(account_id,))
    sink, queue = _sink([endpoint])

    await sink.deliver(_envelope(subject=Subject(type='account', id=str(account_id))))

    assert len(queue.sent) == 1


async def test_a_targeted_endpoint_hears_nothing_about_other_accounts() -> None:
    endpoint = FakeEndpoint(patterns=('account.*',), accounts=(uuid.uuid4(),))
    sink, queue = _sink([endpoint])

    await sink.deliver(_envelope(subject=Subject(type='account', id=str(uuid.uuid4()))))

    assert queue.sent == []


async def test_an_event_concerning_nobody_reaches_only_untargeted_endpoints() -> None:
    """The rule that keeps "these users" from meaning "everything"."""
    targeted = FakeEndpoint(patterns=('*',), accounts=(uuid.uuid4(),), label='targeted')
    untargeted = FakeEndpoint(patterns=('*',), label='untargeted')
    sink, queue = _sink([targeted, untargeted])

    await sink.deliver(_envelope('system.started', data={'workers': 1, 'migrated': True}))

    assert [sent.label for sent in queue.sent] == ['untargeted']


async def test_group_targeting_resolves_membership() -> None:
    group_id, member_id = uuid.uuid4(), uuid.uuid4()
    endpoint = FakeEndpoint(patterns=('account.*',), groups=(group_id,))
    sink, queue = _sink([endpoint], members={group_id: {member_id}})

    await sink.deliver(_envelope(subject=Subject(type='account', id=str(member_id))))

    assert len(queue.sent) == 1


async def test_group_targeting_excludes_a_non_member() -> None:
    group_id = uuid.uuid4()
    endpoint = FakeEndpoint(patterns=('account.*',), groups=(group_id,))
    sink, queue = _sink([endpoint], members={group_id: {uuid.uuid4()}})

    await sink.deliver(_envelope(subject=Subject(type='account', id=str(uuid.uuid4()))))

    assert queue.sent == []


async def test_membership_is_resolved_once_for_all_endpoints() -> None:
    """One query per publish, not one per endpoint: this runs on every published event."""
    group_id, member_id = uuid.uuid4(), uuid.uuid4()
    calls: list[set[uuid.UUID]] = []

    async def load() -> list[Any]:
        return [
            FakeEndpoint(patterns=('*',), groups=(group_id,), label='a'),
            FakeEndpoint(patterns=('*',), groups=(group_id,), label='b'),
        ]

    async def accounts_in(group_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        calls.append(group_ids)
        return {member_id}

    queue = FakeQueue()
    sink = WebhookSink(load_endpoints=load, accounts_in_groups=accounts_in, queue=queue.send)

    await sink.deliver(_envelope(subject=Subject(type='account', id=str(member_id))))

    assert len(calls) == 1
    assert len(queue.sent) == 2


async def test_no_membership_query_when_no_endpoint_targets_a_group() -> None:
    """The common case must not pay for the feature."""
    calls: list[set[uuid.UUID]] = []

    async def load() -> list[Any]:
        return [FakeEndpoint(patterns=('*',))]

    async def accounts_in(group_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        calls.append(group_ids)
        return set()

    queue = FakeQueue()
    sink = WebhookSink(load_endpoints=load, accounts_in_groups=accounts_in, queue=queue.send)

    await sink.deliver(_envelope())

    assert calls == []


async def test_the_payload_carries_the_envelope_as_published() -> None:
    """A consumer gets what every other sink got, sanitization included."""
    endpoint = FakeEndpoint(patterns=('*',))
    sink, queue = _sink([endpoint])
    envelope = _envelope()

    await sink.deliver(envelope)

    assert queue.sent[0].event['name'] == 'account.created'
    assert queue.sent[0].event['schema'] == envelope.schema


async def test_a_queue_failure_does_not_propagate() -> None:
    """The publisher already isolates sinks; this keeps one endpoint from starving the rest."""

    async def load() -> list[Any]:
        return [FakeEndpoint(patterns=('*',), label='first'), FakeEndpoint(patterns=('*',), label='second')]

    queued: list[str] = []

    async def queue(payload: Delivery) -> str:
        if payload.label == 'first':
            raise ConnectionError('broker unreachable')
        queued.append(payload.label)
        return 'ok'

    sink = WebhookSink(load_endpoints=load, accounts_in_groups=_never, queue=queue)

    await sink.deliver(_envelope())

    assert queued == ['second']


async def _never(group_ids: set[uuid.UUID]) -> set[uuid.UUID]:
    return set()


@pytest.mark.parametrize('name', ['account.created', 'auth.signed_in', 'config.changed'])
async def test_the_everything_filter_carries_every_family(name: str) -> None:
    endpoint = FakeEndpoint(patterns=('*',))
    sink, queue = _sink([endpoint])

    await sink.deliver(build(name, instance='web-1', allow_undeclared=True))

    assert len(queue.sent) == 1
