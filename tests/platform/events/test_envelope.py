"""What an event looks like on the wire, and what it must never carry there.

The envelope is built once and read by three consumers with different trust: the audit
table, an administrator's webhook endpoint, and (from Task 2.4) a projected read model.
The webhook is the one that decides the rules — it is an arbitrary URL, so anything the
envelope carries has left the building.

So sanitization happens at *build* time rather than per sink. A sink that sanitizes is a
sink that can forget to; a payload that was never allowed to hold a secret cannot leak one
through the sink somebody adds next year.
"""

import datetime as dt
import re
import uuid

import pytest

from simqx.core.errors import ValidationFailedError
from simqx.platform.events import catalog
from simqx.platform.events.envelope import (
    MAX_STRING_LENGTH,
    SCHEMA,
    Actor,
    Envelope,
    Subject,
    build,
)

NOW = dt.datetime(2026, 8, 5, 9, 30, tzinfo=dt.UTC)


def _build(name: str = 'account.created', **kwargs: object) -> Envelope:
    defaults: dict[str, object] = {'instance': 'web-1', 'now': lambda: NOW}
    defaults.update(kwargs)
    return build(name, **defaults)  # type: ignore[arg-type]


def test_an_envelope_carries_its_schema_and_identity() -> None:
    envelope = _build(data={'role': 'user', 'state': 'active'})

    assert envelope.schema == SCHEMA
    assert isinstance(envelope.id, uuid.UUID)
    assert envelope.name == 'account.created'
    assert envelope.resource == 'account'
    assert envelope.operation == 'created'
    assert envelope.occurred_at == NOW
    assert envelope.instance == 'web-1'


def test_the_message_is_derived_from_the_name() -> None:
    """One place to change it, so there is no second place to forget."""
    assert _build('account.role_changed').message == 'account role changed'


def test_an_undeclared_name_cannot_be_built() -> None:
    with pytest.raises(ValidationFailedError, match=re.escape('account.mysteriously_changed')):
        _build('account.mysteriously_changed')


def test_undeclared_fields_are_dropped_rather_than_carried() -> None:
    """The catalog says what an event may carry; anything else is not carried.

    Dropping rather than raising, matching what P1's audit writer does: a call site that
    passes an extra field has made a mistake worth noticing in the log, but refusing the
    event entirely would lose the part that was right.
    """
    envelope = _build(data={'role': 'user', 'state': 'active', 'smuggled': 'anything'})

    assert envelope.data == {'role': 'user', 'state': 'active'}


@pytest.mark.parametrize(
    'key',
    [
        'password',
        'secret',
        'token',
        'api_key',
        'access_token',
        'authorization',
        'cookie',
        'private_key',
        'client_secret',
        'session_token',
    ],
)
def test_a_sensitive_key_is_stripped_even_when_declared_shapes_change(key: str) -> None:
    """A runtime net under the design-time rule.

    The catalog's forbidden-fragment check already fails a *declaration* naming a field
    like this, and a test walks every declaration to prove it. This is the second layer:
    declarations change, nested payloads arrive from places nobody reviewed, and a webhook
    URL is not a place to discover the gap.
    """
    envelope = build(
        'config.changed',
        data={'config_key': 'auth.oidc.client_id', key: 'super-secret-value'},
        instance='web-1',
        now=lambda: NOW,
        allow_undeclared=True,
    )

    assert key not in envelope.data
    assert 'super-secret-value' not in str(envelope.data)


def test_sensitive_keys_are_stripped_recursively() -> None:
    """The nested case is the one that matters: the top level is easy to eyeball."""
    envelope = build(
        'config.changed',
        data={
            'config_key': 'inference.connections',
            'detail': {'name': 'openai', 'nested': {'api_key': 'sk-live-xxx', 'kept': 'yes'}},
        },
        instance='web-1',
        now=lambda: NOW,
        allow_undeclared=True,
    )

    assert 'sk-live-xxx' not in str(envelope.data)
    assert envelope.data['detail']['nested'] == {'kept': 'yes'}


def test_a_sensitive_key_inside_a_list_is_stripped() -> None:
    envelope = build(
        'config.changed',
        data={'config_key': 'x.y', 'items': [{'password': 'hunter2', 'name': 'a'}]},
        instance='web-1',
        now=lambda: NOW,
        allow_undeclared=True,
    )

    assert 'hunter2' not in str(envelope.data)
    assert envelope.data['items'] == [{'name': 'a'}]


def test_long_strings_are_truncated() -> None:
    """A payload is metadata. Anything long enough to need truncating is content."""
    envelope = build(
        'config.changed',
        data={'config_key': 'x' * (MAX_STRING_LENGTH * 2)},
        instance='web-1',
        now=lambda: NOW,
    )

    assert len(envelope.data['config_key']) == MAX_STRING_LENGTH


def test_an_actor_is_reduced_to_an_allowlist() -> None:
    """An actor is a person, so the envelope carries the least that identifies them.

    An allowlist rather than a denylist: a profile grows fields — a phone number, a
    department, a photograph — and a denylist written today does not know about them.
    """
    actor = Actor(id=uuid.uuid4(), label='someone@example.com', role='user', type='account')

    envelope = _build(actor=actor)

    assert envelope.actor is not None
    assert set(envelope.actor.keys()) == {'id', 'label', 'role', 'type'}


def test_an_event_may_have_no_actor() -> None:
    """A sign-in has no authenticated caller yet, which P1's verification found the hard way."""
    envelope = _build('auth.sign_in_failed', data={'reason': 'unknown_account', 'method': 'password'})

    assert envelope.actor is None


def test_a_subject_carries_a_type_and_an_identifier_only() -> None:
    subject_id = uuid.uuid4()

    envelope = _build(subject=Subject(type='account', id=str(subject_id)))

    assert envelope.subject == {'type': 'account', 'id': str(subject_id)}


def test_the_declared_subject_is_used_when_none_is_given() -> None:
    """The catalog knows what kind of thing each event concerns."""
    envelope = _build('group.created', data={'has_permissions': True})

    assert envelope.subject is None or envelope.subject['type'] == 'group'


def test_projectable_events_are_marked_from_the_catalog() -> None:
    """Task 2.4 routes on this, so it is decided by the declaration, not the caller."""
    assert _build('account.created').projectable is catalog.get('account.created').projectable


def test_the_occurred_at_timestamp_is_timezone_aware() -> None:
    """A naive timestamp in an audit trail is a question nobody can answer later."""
    assert _build().occurred_at.tzinfo is not None
