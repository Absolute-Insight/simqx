"""Groups, and the documents they carry.

A group is a set of accounts plus a permission document. The document is validated
against the registry when it is saved, because a typo caught here is a corrected form
while the same typo caught nowhere is a permission an administrator believes they granted.

Changing what a group grants — or who is in it — revokes its members' sessions. A
session carries permissions resolved at sign-in, so without that an administrator's change
would appear to do nothing until people happened to sign in again.
"""

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.errors import ConflictError, NotFoundError
from simqx.core.logging import get_logger
from simqx.platform.identity.models import Account, Group, GroupMember
from simqx.platform.identity.permissions import PermissionRegistry
from simqx.platform.identity.services.accounts import SECTION
from simqx.platform.identity.services.auth import granted_sections, require_section

logger = get_logger(__name__)


class GroupService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, permissions: PermissionRegistry) -> None:
        self._sessions = session_factory
        self._permissions = permissions

    async def list_groups(self) -> Sequence[Group]:
        async with self._sessions() as session:
            return (await session.execute(select(Group).order_by(Group.name))).scalars().all()

    async def member_ids(self, group_id: uuid.UUID) -> set[uuid.UUID]:
        async with self._sessions() as session:
            rows = (
                await session.execute(select(GroupMember.account_id).where(GroupMember.group_id == group_id))
            ).scalars()
            return set(rows)

    async def groups_for(self, account_id: uuid.UUID) -> Sequence[Group]:
        async with self._sessions() as session:
            return (
                (
                    await session.execute(
                        select(Group)
                        .join(GroupMember, GroupMember.group_id == Group.id)
                        .where(GroupMember.account_id == account_id)
                        .order_by(Group.name)
                    )
                )
                .scalars()
                .all()
            )

    async def create(
        self,
        actor: Account,
        *,
        name: str,
        description: str = '',
        permissions: Mapping[str, Any] | None = None,
    ) -> Group:
        await self._require_section(actor)
        document = dict(permissions or {})
        self._permissions.validate_document(document)

        async with self._sessions() as session:
            group = Group(name=name.strip(), description=description, permissions=document)
            session.add(group)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('A group with that name already exists.') from exc

        logger.info('group_created', group_id=str(group.id), actor_id=str(actor.id))
        return group

    async def set_permissions(self, actor: Account, group_id: uuid.UUID, permissions: Mapping[str, Any]) -> Group:
        """Replace a group's document, and end its members' sessions."""
        await self._require_section(actor)
        document = dict(permissions)
        self._permissions.validate_document(document)

        async with self._sessions() as session:
            group = await self._load(session, group_id)
            group.permissions = document
            await self._revoke_member_sessions(session, group_id)
            await session.commit()

        logger.info('group_permissions_changed', group_id=str(group_id), actor_id=str(actor.id))
        return group

    async def add_member(self, actor: Account, group_id: uuid.UUID, account_id: uuid.UUID) -> None:
        """Add a member. Idempotent: adding twice is not an error.

        Administrators script this, and a script that fails on a member who is already
        there is a script people stop running.
        """
        await self._require_section(actor)

        async with self._sessions() as session:
            await self._load(session, group_id)
            existing = (
                await session.execute(
                    select(GroupMember).where(GroupMember.group_id == group_id, GroupMember.account_id == account_id)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return

            account = await session.get(Account, account_id)
            if account is None:
                raise NotFoundError('account', str(account_id))

            session.add(GroupMember(group_id=group_id, account_id=account_id))
            account.tokens_revoked_before = dt.datetime.now(dt.UTC)
            await session.commit()

        logger.info('group_member_added', group_id=str(group_id), account_id=str(account_id))

    async def remove_member(self, actor: Account, group_id: uuid.UUID, account_id: uuid.UUID) -> None:
        await self._require_section(actor)

        async with self._sessions() as session:
            await session.execute(
                delete(GroupMember).where(GroupMember.group_id == group_id, GroupMember.account_id == account_id)
            )
            account = await session.get(Account, account_id)
            if account is not None:
                account.tokens_revoked_before = dt.datetime.now(dt.UTC)
            await session.commit()

        logger.info('group_member_removed', group_id=str(group_id), account_id=str(account_id))

    async def delete(self, actor: Account, group_id: uuid.UUID) -> None:
        """Delete a group. Memberships cascade; members' sessions are revoked first."""
        await self._require_section(actor)

        async with self._sessions() as session:
            group = await self._load(session, group_id)
            await self._revoke_member_sessions(session, group_id)
            await session.delete(group)
            await session.commit()

        logger.info('group_deleted', group_id=str(group_id), actor_id=str(actor.id))

    # -- helpers ---------------------------------------------------------------

    async def _revoke_member_sessions(self, session: AsyncSession, group_id: uuid.UUID) -> None:
        """Stamp every member, in one statement rather than one per member."""
        member_ids = (
            (await session.execute(select(GroupMember.account_id).where(GroupMember.group_id == group_id)))
            .scalars()
            .all()
        )
        if member_ids:
            await session.execute(
                update(Account).where(Account.id.in_(member_ids)).values(tokens_revoked_before=dt.datetime.now(dt.UTC))
            )

    async def _load(self, session: AsyncSession, group_id: uuid.UUID) -> Group:
        group = await session.get(Group, group_id)
        if group is None:
            raise NotFoundError('group', str(group_id))
        return group

    async def _require_section(self, actor: Account) -> None:
        async with self._sessions() as session:
            granted = await granted_sections(session, actor)
        require_section(actor, SECTION, granted=granted)


__all__ = ['GroupService']
