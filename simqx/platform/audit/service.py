"""Recording events, and reading them back.

Two rules shape the writer:

**A payload carries metadata only**, and undeclared fields are dropped rather than stored.
The catalog declares what each event may carry, so a call site that passes something else
does not quietly widen the trail — and a stray value cannot become a second copy of what
redaction was protecting.

**Recording must not fail the operation it records.** A compliance write is important, but a
sign-in that fails because the audit table was briefly unreachable is worse than a gap: the
gap is visible in the log, the outage is visible to everyone. So a failure to write is logged
loudly and the caller proceeds.
"""

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.logging import get_logger
from simqx.platform.audit.models import AuditEvent
from simqx.platform.events import catalog

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RequestContext:
    """What the request plane knows, when an event came from a request."""

    request_id: str | None = None
    method: str | None = None
    path: str | None = None
    status: int | None = None
    client_address: str | None = None
    user_agent: str | None = None


class AuditService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def record(
        self,
        event: str,
        *,
        source: catalog.Source = catalog.Source.API,
        actor_id: uuid.UUID | None = None,
        actor_label: str | None = None,
        subject_id: str | None = None,
        data: dict[str, Any] | None = None,
        context: RequestContext | None = None,
    ) -> None:
        """Record an event, or log why it could not be recorded.

        The event name is validated against the catalog *before* anything is attempted, so an
        undeclared name is a programming error that surfaces immediately rather than a row
        nobody expected.
        """
        declaration = catalog.get(event)
        payload = self._filter_payload(declaration, data or {})
        request = context or RequestContext()

        row = AuditEvent(
            event=event,
            actor_id=actor_id,
            actor_label=actor_label,
            source=source.value,
            subject_type=declaration.subject,
            subject_id=subject_id,
            data=payload,
            request_id=request.request_id,
            method=request.method,
            path=request.path,
            status=request.status,
            client_address=request.client_address,
            user_agent=request.user_agent,
            occurred_at=dt.datetime.now(dt.UTC),
        )

        try:
            async with self._sessions() as session:
                session.add(row)
                await session.commit()
        except Exception:
            # Never fail the operation being recorded. A visible gap in the trail beats an
            # outage caused by the trail, and the log line is what makes the gap visible.
            logger.error('audit_write_failed', audit_event=event, source=source.value)

    def _filter_payload(self, declaration: catalog.EventType, data: dict[str, Any]) -> dict[str, Any]:
        """Keep only what the declaration permits.

        Dropping rather than raising: a caller passing an extra field has made a mistake worth
        noticing, but refusing to record the event at all would lose the part that was right.
        """
        permitted = {name for name in declaration.fields if name}
        kept = {name: value for name, value in data.items() if name in permitted}

        dropped = set(data) - set(kept)
        if dropped:
            logger.info('audit_fields_dropped', audit_event=declaration.name, fields=sorted(dropped))

        return kept

    async def query(
        self,
        *,
        event: str | None = None,
        actor_id: uuid.UUID | None = None,
        subject_id: str | None = None,
        since: dt.datetime | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AuditEvent]:
        """Read the trail. Newest first, because that is what an investigation asks for."""
        statement = select(AuditEvent).order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())

        if event is not None:
            statement = statement.where(AuditEvent.event == event)
        if actor_id is not None:
            statement = statement.where(AuditEvent.actor_id == actor_id)
        if subject_id is not None:
            statement = statement.where(AuditEvent.subject_id == subject_id)
        if since is not None:
            statement = statement.where(AuditEvent.occurred_at >= since)

        async with self._sessions() as session:
            return (
                (await session.execute(statement.limit(min(max(1, limit), 1000)).offset(max(0, offset))))
                .scalars()
                .all()
            )

    async def prune(self, *, older_than: dt.datetime) -> int:
        """Delete records past their retention.

        An audit trail kept forever is its own liability: it is a growing record about people,
        and holding it longer than the obligation requires is the opposite of careful.
        """
        async with self._sessions() as session:
            result = await session.execute(delete(AuditEvent).where(AuditEvent.occurred_at < older_than))
            await session.commit()

        # `execute` is typed to return a plain Result; a DML statement always yields the
        # cursor-backed subclass, and `rowcount` lives there.
        removed = cast(CursorResult[Any], result).rowcount or 0
        logger.info('audit_pruned', removed=removed, older_than=older_than.isoformat())
        return removed


__all__ = ['AuditService', 'RequestContext']
