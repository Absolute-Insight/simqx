"""Reading and writing webhook configuration.

Reads return *snapshots* rather than ORM rows. Two reasons: the delivery rules are written
against a protocol so they can be exercised without a database, and a row that escapes its
session lazy-loads on attribute access — inside the publish path, where the session is
already closed. A snapshot is the shape the rules want and cannot surprise anyone later.

Group membership is resolved in one query for however many groups the matching endpoints
target, because this runs on every published event.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.errors import NotFoundError
from simqx.platform.events.filters import validate_pattern
from simqx.platform.events.models import (
    EventWebhook,
    EventWebhookAccount,
    EventWebhookFilter,
    EventWebhookGroup,
)
from simqx.platform.identity.models import GroupMember


@dataclass(frozen=True, slots=True)
class EndpointSnapshot:
    """One endpoint, detached from its session, in the shape delivery reads."""

    id: uuid.UUID
    label: str
    url: str
    patterns: tuple[str, ...] = field(default_factory=tuple)
    account_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)
    group_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)

    @property
    def is_targeted(self) -> bool:
        return bool(self.account_ids or self.group_ids)


def snapshot_of(row: EventWebhook) -> EndpointSnapshot:
    return EndpointSnapshot(
        id=row.id,
        label=row.label,
        url=row.url,
        patterns=tuple(entry.pattern for entry in row.filters),
        account_ids=tuple(entry.account_id for entry in row.accounts),
        group_ids=tuple(entry.group_id for entry in row.groups),
    )


class WebhookRepository:
    """Webhook endpoints, as configuration and as delivery targets."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def enabled_endpoints(self) -> Sequence[EndpointSnapshot]:
        """Every endpoint currently accepting events."""
        async with self._sessions() as session:
            rows = (await session.execute(select(EventWebhook).where(EventWebhook.enabled))).scalars().all()
            return [snapshot_of(row) for row in rows]

    async def all_endpoints(self) -> Sequence[EndpointSnapshot]:
        """Every endpoint, enabled or not. The administrative listing."""
        async with self._sessions() as session:
            rows = (await session.execute(select(EventWebhook).order_by(EventWebhook.label))).scalars().all()
            return [snapshot_of(row) for row in rows]

    async def accounts_in_groups(self, group_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        """Members of any of these groups, in one query."""
        if not group_ids:
            return set()

        async with self._sessions() as session:
            found = await session.execute(
                select(GroupMember.account_id).where(GroupMember.group_id.in_(group_ids)).distinct()
            )
            return set(found.scalars().all())

    async def create(
        self,
        *,
        label: str,
        url: str,
        patterns: Sequence[str],
        enabled: bool = True,
        account_ids: Sequence[uuid.UUID] = (),
        group_ids: Sequence[uuid.UUID] = (),
    ) -> EndpointSnapshot:
        """Add an endpoint. Filters are validated here, before anything is stored.

        At save rather than at delivery: a filter naming no declared event never fires, and
        the endpoint then looks broken rather than misconfigured.
        """
        checked = [validate_pattern(pattern) for pattern in patterns]

        async with self._sessions() as session:
            row = EventWebhook(label=label, url=url, enabled=enabled)
            row.filters = [EventWebhookFilter(pattern=pattern) for pattern in dict.fromkeys(checked)]
            row.accounts = [EventWebhookAccount(account_id=account_id) for account_id in dict.fromkeys(account_ids)]
            row.groups = [EventWebhookGroup(group_id=group_id) for group_id in dict.fromkeys(group_ids)]
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return snapshot_of(row)

    async def set_enabled(self, webhook_id: uuid.UUID, *, enabled: bool) -> EndpointSnapshot:
        """Silence an endpoint without discarding its configuration."""
        async with self._sessions() as session:
            row = await session.get(EventWebhook, webhook_id)
            if row is None:
                raise NotFoundError('webhook')
            row.enabled = enabled
            await session.commit()
            await session.refresh(row)
            return snapshot_of(row)

    async def delete(self, webhook_id: uuid.UUID) -> None:
        async with self._sessions() as session:
            row = await session.get(EventWebhook, webhook_id)
            if row is None:
                raise NotFoundError('webhook')
            await session.delete(row)
            await session.commit()


__all__ = ['EndpointSnapshot', 'WebhookRepository', 'snapshot_of']
