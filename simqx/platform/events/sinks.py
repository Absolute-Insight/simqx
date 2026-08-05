"""Where published events go.

Two sinks in this task. The audit sink writes the queryable trail P1 built, and the log
sink emits the line that survives the database being unavailable — the same argument the
redaction work makes about its own trail: a record that exists only in a table disappears
exactly when the deployment is in trouble and the record matters most.

The webhook sink follows in this task's second half. It is a queued task rather than an
inline call, because an administrator's endpoint is the one sink that can be arbitrarily
slow and must not hold a request open.
"""

import uuid
from typing import Final

from simqx.core.logging import get_logger
from simqx.platform.audit.service import AuditService
from simqx.platform.events.catalog import Source
from simqx.platform.events.envelope import Envelope

#: A logger of its own, so an operator can route the event stream somewhere separate from
#: application logs without filtering on message text.
EVENT_LOGGER: Final = 'simqx.events'

logger = get_logger(__name__)


class AuditSink:
    """Writes the event to the queryable trail.

    A thin adapter over P1's writer rather than a second writer: `AuditService.record`
    already validates the name against the catalog, drops undeclared fields and absorbs its
    own failures. Re-filtering an already-sanitized payload is idempotent, and the
    alternative — a second insert path — is how two trails start disagreeing.
    """

    name = 'audit'

    def __init__(self, audit: AuditService) -> None:
        self._audit = audit

    async def deliver(self, envelope: Envelope) -> None:
        actor = envelope.actor or {}
        await self._audit.record(
            envelope.name,
            source=_source_of(envelope),
            actor_id=_as_uuid(actor.get('id')),
            actor_label=actor.get('label'),
            subject_id=(envelope.subject or {}).get('id'),
            data=dict(envelope.data),
        )


class LogSink:
    """Emits the event as a structured log line.

    Always, and regardless of what the audit sink managed to do. A deployment whose database
    is unreachable is precisely when somebody needs to know what happened, and this is the
    record that does not depend on one.

    The payload goes under a single key rather than being spread across the line: a payload
    field called `event` or `timestamp` would otherwise collide with what the logger owns,
    which is a failure mode this codebase has already met once.
    """

    name = 'log'

    def __init__(self) -> None:
        self._logger = get_logger(EVENT_LOGGER)

    async def deliver(self, envelope: Envelope) -> None:
        self._logger.info(
            envelope.name,
            event_id=str(envelope.id),
            resource=envelope.resource,
            operation=envelope.operation,
            source=envelope.source,
            instance=envelope.instance,
            actor_id=(envelope.actor or {}).get('id'),
            subject_id=(envelope.subject or {}).get('id'),
            data=envelope.data,
        )


def _source_of(envelope: Envelope) -> Source:
    try:
        return Source(envelope.source)
    except ValueError:
        logger.warning('event_source_unknown', source=envelope.source, event_name=envelope.name)
        return Source.SYSTEM


def _as_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


__all__ = ['EVENT_LOGGER', 'AuditSink', 'LogSink']
