"""The event envelope, sanitized where it is built.

Three consumers read an envelope, and they do not have the same trust: the audit table
stays inside the deployment, a projected read model is ours, and an administrator's webhook
endpoint is an arbitrary URL on the internet. The webhook sets the rules for all of them,
because anything the envelope carries has already left the building by the time a sink is
choosing what to do with it.

So sanitization happens once, here, at build time. A sink that sanitizes is a sink that can
forget to, and the sink somebody adds next year is the one that will. Three rules:

**Only declared fields.** The catalog says what each event may carry; anything else is
dropped and logged, matching what P1's audit writer already does at its own boundary.

**Sensitive keys are stripped, recursively, whatever they are called.** This sits *under*
the catalog's design-time rule rather than replacing it: a test already fails any
declaration naming a field like `password`, and this is the net for payloads that nest,
change shape, or come from code nobody reviewed with this in mind.

**Strings are truncated.** A payload is metadata; anything long enough to need truncating
is content, and content is what the redaction work exists to keep out of the trail.
"""

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from simqx.core.db import uuid7
from simqx.core.logging import get_logger
from simqx.platform.events import catalog

logger = get_logger(__name__)

#: The envelope's own version. A consumer that has to cope with two shapes needs to be able
#: to tell which one it is holding, and a webhook consumer is code we do not control.
SCHEMA: Final = 'simqx.event/1'

#: Metadata, not content. Long enough for an identifier or a reason, short enough that no
#: value in here is worth reading as a message.
MAX_STRING_LENGTH: Final = 1000

#: Key names that never travel, whatever the surrounding declaration says. Matched as
#: substrings, so `client_secret` and `refresh_token` are covered by their stem.
#:
#: "key" is not among them, and not by omission. A blanket `*_key` rule strips
#: `config_key` — the field P1's configuration events use to say *which* setting changed,
#: which is the useful half of the event and not a credential. The catalog's design-time
#: rule makes the same judgement: `FORBIDDEN_FIELD_FRAGMENTS` lists `secret` and `token`
#: and deliberately not `key`. So credential-shaped key names are named individually,
#: which is more to maintain and does not silently delete legitimate metadata.
SENSITIVE_KEY_FRAGMENTS: Final = frozenset(
    {
        'password',
        'passphrase',
        'secret',
        'token',
        'credential',
        'authorization',
        'cookie',
        'signature',
        'api_key',
        'apikey',
        'access_key',
        'private_key',
        'encryption_key',
        'signing_key',
        'session_key',
    }
)

#: The only fields of an actor that travel. An allowlist because a profile grows fields — a
#: phone number, a department, a photograph — and a denylist written today does not know
#: about the ones added later.
ACTOR_FIELDS: Final = ('id', 'label', 'role', 'type')


@dataclass(frozen=True, slots=True)
class Actor:
    """Who did it, reduced to what an event may say about a person."""

    id: uuid.UUID | None = None
    label: str | None = None
    role: str | None = None
    type: str = 'account'


@dataclass(frozen=True, slots=True)
class Subject:
    """What it was done to."""

    type: str
    id: str | None = None


class Envelope(msgspec.Struct, frozen=True, kw_only=True):
    """One event, ready for any sink."""

    schema: str
    id: uuid.UUID
    name: str
    resource: str
    operation: str
    occurred_at: dt.datetime
    instance: str
    source: str
    projectable: bool
    message: str
    description: str
    actor: dict[str, Any] | None = None
    subject: dict[str, Any] | None = None
    data: dict[str, Any] = msgspec.field(default_factory=dict)


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(fragment in lowered for fragment in SENSITIVE_KEY_FRAGMENTS)


def sanitize(value: Any) -> Any:
    """Strip sensitive keys and truncate strings, all the way down.

    Recursive because the top level is the part somebody eyeballs in review; the nested
    dictionary three calls deep is the one that carries a provider's API key.
    """
    match value:
        case dict():
            return {key: sanitize(item) for key, item in value.items() if not _is_sensitive(str(key))}
        case list() | tuple():
            return [sanitize(item) for item in value]
        case str():
            return value[:MAX_STRING_LENGTH]
        case _:
            return value


def build(
    name: str,
    *,
    instance: str,
    source: catalog.Source = catalog.Source.API,
    actor: Actor | None = None,
    subject: Subject | None = None,
    data: dict[str, Any] | None = None,
    now: Callable[[], dt.datetime] | None = None,
    allow_undeclared: bool = False,
) -> Envelope:
    """Build an envelope for a declared event.

    `allow_undeclared` keeps fields the catalog does not name. It exists for events whose
    payload genuinely varies — a configuration change reporting which key moved — and it
    does not weaken sanitization, which runs either way. Default off: a payload the catalog
    describes is a payload a consumer can rely on.
    """
    declaration = catalog.get(name)
    clock = now or (lambda: dt.datetime.now(dt.UTC))

    payload = sanitize(data or {})
    if not allow_undeclared:
        permitted = {field for field in declaration.fields if field}
        dropped = sorted(set(payload) - permitted)
        if dropped:
            # `event_name`, not `event`: structlog owns that key for the message itself,
            # which is why P1's audit writer says `audit_event`.
            logger.info('event_fields_dropped', event_name=name, fields=dropped)
        payload = {key: item for key, item in payload.items() if key in permitted}

    return Envelope(
        schema=SCHEMA,
        id=uuid7(),
        name=declaration.name,
        resource=declaration.resource,
        operation=declaration.operation,
        occurred_at=clock(),
        instance=instance,
        source=source.value,
        projectable=declaration.projectable,
        message=declaration.message,
        description=declaration.description,
        actor=_actor_fields(actor),
        subject=_subject_fields(subject),
        data=payload,
    )


def _actor_fields(actor: Actor | None) -> dict[str, Any] | None:
    if actor is None:
        return None
    return {name: _plain(getattr(actor, name)) for name in ACTOR_FIELDS}


def _subject_fields(subject: Subject | None) -> dict[str, Any] | None:
    if subject is None:
        return None
    return {'type': subject.type, 'id': subject.id}


def _plain(value: Any) -> Any:
    return str(value) if isinstance(value, uuid.UUID) else value


__all__ = [
    'ACTOR_FIELDS',
    'MAX_STRING_LENGTH',
    'SCHEMA',
    'SENSITIVE_KEY_FRAGMENTS',
    'Actor',
    'Envelope',
    'Subject',
    'build',
    'sanitize',
]
