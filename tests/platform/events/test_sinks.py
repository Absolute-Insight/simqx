"""The two sinks this task ships, and the division of labour between them.

The audit sink is an adapter, not a second writer: everything about validation, field
filtering and failure absorption already lives in P1's `AuditService`, and a second insert
path is how two trails start disagreeing about the same event.

The log sink exists because the table can be unavailable. That is not a hypothetical — it is
the reason P1's writer logs and proceeds instead of raising — and a deployment in enough
trouble to lose its database is exactly when somebody needs to read what happened.
"""

import uuid
from typing import Any

from simqx.platform.events.catalog import Source
from simqx.platform.events.envelope import Actor, Subject, build
from simqx.platform.events.publisher import EventBus
from simqx.platform.events.sinks import AuditSink, LogSink


class FakeAudit:
    """Records what the sink asked the writer to do."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record(self, event: str, **kwargs: Any) -> None:
        self.calls.append({'event': event, **kwargs})


def _envelope(name: str = 'account.created', **kwargs: Any) -> Any:
    return build(name, instance='web-1', **kwargs)


async def test_the_audit_sink_hands_the_event_to_the_writer() -> None:
    audit = FakeAudit()
    actor_id = uuid.uuid4()
    subject_id = uuid.uuid4()

    await AuditSink(audit).deliver(  # type: ignore[arg-type]
        _envelope(
            actor=Actor(id=actor_id, label='admin@example.com', role='sysadmin'),
            subject=Subject(type='account', id=str(subject_id)),
            data={'role': 'user', 'state': 'active'},
        )
    )

    assert audit.calls == [
        {
            'event': 'account.created',
            'source': Source.API,
            'actor_id': actor_id,
            'actor_label': 'admin@example.com',
            'subject_id': str(subject_id),
            'data': {'role': 'user', 'state': 'active'},
        }
    ]


async def test_an_event_with_no_actor_is_recorded_without_one() -> None:
    """P1's verification found sign-ins recorded with no actor: the endpoint does not
    authenticate, so there is nobody to attribute it to. That must stay expressible.
    """
    audit = FakeAudit()

    await AuditSink(audit).deliver(  # type: ignore[arg-type]
        _envelope('auth.sign_in_failed', data={'reason': 'unknown_account', 'method': 'password'})
    )

    assert audit.calls[0]['actor_id'] is None
    assert audit.calls[0]['actor_label'] is None


async def test_an_unrecognised_source_degrades_to_system() -> None:
    """Refusing to record would lose the event over a label."""
    audit = FakeAudit()
    envelope = _envelope(data={'role': 'user', 'state': 'active'})
    tampered = type(envelope)(**{**{f: getattr(envelope, f) for f in envelope.__struct_fields__}, 'source': 'nonsense'})

    await AuditSink(audit).deliver(tampered)  # type: ignore[arg-type]

    assert audit.calls[0]['source'] is Source.SYSTEM


async def test_the_log_sink_does_not_raise_on_a_payload_that_shadows_a_log_field() -> None:
    """A payload key called `event` or `timestamp` must not break the line.

    The payload travels under one key for exactly this reason; this test is what stops
    somebody spreading it back across the line for readability.
    """
    envelope = build(
        'config.changed',
        instance='web-1',
        data={'config_key': 'general.name', 'event': 'shadowing', 'timestamp': 'also shadowing'},
        allow_undeclared=True,
    )

    await LogSink().deliver(envelope)


async def test_both_sinks_are_reachable_through_the_bus() -> None:
    audit = FakeAudit()
    bus = EventBus(sinks=[AuditSink(audit), LogSink()], instance='web-1')  # type: ignore[arg-type]

    await bus.publish('system.started', data={'workers': 4, 'migrated': True})

    assert [call['event'] for call in audit.calls] == ['system.started']
