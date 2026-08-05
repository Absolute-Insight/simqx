"""Reading the audit trail.

Behind the `audit` administrative section, so a compliance role can read the trail without
holding the rest of administration — which is the point of sections existing.

Read-only, and there is deliberately no write path: a record an administrator can edit is not
a record. Retention removes rows; nothing amends them.
"""

import datetime as dt
import uuid
from typing import Any

import msgspec
from litestar import Request, Router, get
from litestar.di import Provide

from simqx.api.deps import Services, provide_container, section


class AuditRecord(msgspec.Struct, frozen=True):
    """One recorded event, as a reader sees it."""

    id: uuid.UUID
    event: str
    occurred_at: dt.datetime
    source: str
    actor_id: uuid.UUID | None
    actor_label: str | None
    subject_type: str
    subject_id: str | None
    data: dict[str, Any]
    method: str | None
    path: str | None
    status: int | None
    client_address: str | None


@get('/events', summary='Read the audit trail', guards=[section('audit')])
async def read_events(
    request: Request,
    services: Services,
) -> list[AuditRecord]:
    """The trail, newest first.

    Filters are read from the query string: event name, actor, subject, and a lower time
    bound. An investigation asks "what happened to this account" or "what did this person do",
    and both are one request.
    """
    params = request.query_params
    since = params.get('since')

    rows = await services.audit.query(
        event=params.get('event'),
        actor_id=uuid.UUID(params['actor_id']) if params.get('actor_id') else None,
        subject_id=params.get('subject_id'),
        since=dt.datetime.fromisoformat(since) if since else None,
        limit=int(params.get('limit') or 100),
        offset=int(params.get('offset') or 0),
    )

    return [
        AuditRecord(
            id=row.id,
            event=row.event,
            occurred_at=row.occurred_at,
            source=row.source,
            actor_id=row.actor_id,
            actor_label=row.actor_label,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            data=row.data,
            method=row.method,
            path=row.path,
            status=row.status,
            client_address=row.client_address,
        )
        for row in rows
    ]


@get('/catalog', summary='Every event this deployment can record', guards=[section('audit')])
async def read_catalog() -> list[dict[str, Any]]:
    """What the trail is capable of recording, and what each event may carry.

    Published because a reader interpreting a trail needs to know what is absent by design
    rather than absent by accident.
    """
    from simqx.platform.events import catalog

    return [
        {
            'event': event.name,
            'subject': event.subject,
            'description': event.description,
            'fields': [name for name in event.fields if name],
        }
        for event in sorted(catalog.CATALOG.values(), key=lambda item: item.name)
    ]


audit_router = Router(
    path='/audit',
    route_handlers=[read_events, read_catalog],
    dependencies={'services': Provide(provide_container)},
    tags=['audit'],
)

__all__ = ['AuditRecord', 'audit_router']
