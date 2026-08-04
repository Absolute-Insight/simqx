"""Who may reach a resource, and the one filter every controller must use.

This is the platform's access-control layer. It ships with identity because identity
owns it; its consumers are the resources that arrive with later sub-projects — notes,
chats, folders, knowledge bases, prompts, channels — and every one of them shares this
implementation rather than repeating the rules.

The rules below each closed a real hole in the inherited system, and two are subtle
enough to state plainly:

**Pre-existing grants are always preserved.** An editor's autosave replays the whole
grant set, so a filter that simply drops what the caller may not create turns an ordinary
edit into silent unsharing. The filter therefore distinguishes *adding* a grant from
*keeping* one that is already there.

**Group grants come only from the caller's own groups.** A writer could formerly grant
any group access to any resource. The permitted set is exactly the set a group picker
would offer, so the interface and the API cannot drift apart.

No grants at all means owner-only. Absence is the safe default, so ownership is never a
row — a "private" grant would be a row someone could delete, and deleting it would make
a resource unreachable by its own owner.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.errors import PermissionDeniedError
from simqx.core.logging import get_logger
from simqx.platform.identity.models import (
    AccessGrant,
    Account,
    GrantedPermission,
    Group,
    GroupMember,
    PrincipalType,
    Role,
)
from simqx.platform.identity.permissions import PermissionRegistry, check, resolve

logger = get_logger(__name__)

#: The permission required to create each kind of grant.
REQUIRED_PERMISSION: Final = {
    PrincipalType.USER: 'sharing.with_users',
    PrincipalType.GROUP: 'sharing.with_groups',
    PrincipalType.PUBLIC: 'sharing.publicly',
}


@dataclass(frozen=True, slots=True)
class GrantRequest:
    """A grant a caller is asking for."""

    principal_type: PrincipalType
    principal_id: uuid.UUID | None
    permission: GrantedPermission

    @property
    def identity(self) -> tuple[PrincipalType, uuid.UUID | None, GrantedPermission]:
        """What makes two grants the same grant.

        Row identifiers are excluded deliberately: the filter compares a replayed
        request against what is already stored, and those are different rows describing
        the same access.
        """
        return (self.principal_type, self.principal_id, self.permission)

    @property
    def well_formed(self) -> bool:
        if self.principal_type is PrincipalType.PUBLIC:
            return self.principal_id is None
        return self.principal_id is not None


class GrantService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, permissions: PermissionRegistry) -> None:
        self._sessions = session_factory
        self._permissions = permissions

    # -- reading ---------------------------------------------------------------

    async def can_read(
        self, account: Account, resource_type: str, resource_id: uuid.UUID, *, owner_id: uuid.UUID
    ) -> bool:
        return await self._has(account, resource_type, resource_id, owner_id=owner_id, needed=GrantedPermission.READ)

    async def can_write(
        self, account: Account, resource_type: str, resource_id: uuid.UUID, *, owner_id: uuid.UUID
    ) -> bool:
        return await self._has(account, resource_type, resource_id, owner_id=owner_id, needed=GrantedPermission.WRITE)

    async def _has(
        self,
        account: Account,
        resource_type: str,
        resource_id: uuid.UUID,
        *,
        owner_id: uuid.UUID,
        needed: GrantedPermission,
    ) -> bool:
        if account.id == owner_id or account.role is Role.SYSADMIN:
            return True

        async with self._sessions() as session:
            group_ids = await self._group_ids(session, account.id)
            grants = (
                await session.execute(
                    select(AccessGrant.principal_type, AccessGrant.principal_id, AccessGrant.permission).where(
                        AccessGrant.resource_type == resource_type, AccessGrant.resource_id == resource_id
                    )
                )
            ).all()

        for principal_type, principal_id, permission in grants:
            # Write implies read, so a caller never has to check both — and one day one
            # of them would forget.
            if needed is GrantedPermission.READ or permission is GrantedPermission.WRITE:
                if principal_type is PrincipalType.PUBLIC:
                    return True
                if principal_type is PrincipalType.USER and principal_id == account.id:
                    return True
                if principal_type is PrincipalType.GROUP and principal_id in group_ids:
                    return True

        return False

    async def readable_ids(
        self, account: Account, resource_type: str, resource_ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Which of these a caller may read, in one query.

        Listing must not be one query per row. Every list endpoint in the inherited
        system was retrofitted for this; starting batched costs nothing.

        Note this answers only from grants — a caller's own resources are found by
        ownership, which the calling domain already filters on.
        """
        if not resource_ids:
            return set()

        async with self._sessions() as session:
            group_ids = await self._group_ids(session, account.id)
            rows = (
                await session.execute(
                    select(AccessGrant.resource_id, AccessGrant.principal_type, AccessGrant.principal_id).where(
                        AccessGrant.resource_type == resource_type,
                        AccessGrant.resource_id.in_(resource_ids),
                    )
                )
            ).all()

        readable: set[uuid.UUID] = set()
        for resource_id, principal_type, principal_id in rows:
            if (
                principal_type is PrincipalType.PUBLIC
                or (principal_type is PrincipalType.USER and principal_id == account.id)
                or (principal_type is PrincipalType.GROUP and principal_id in group_ids)
            ):
                readable.add(resource_id)
        return readable

    # -- writing ---------------------------------------------------------------

    async def replace(
        self,
        actor: Account,
        resource_type: str,
        resource_id: uuid.UUID,
        *,
        owner_id: uuid.UUID,
        requested: Iterable[GrantRequest],
    ) -> list[AccessGrant]:
        """Set the grants on a resource to exactly this set, after filtering.

        Destructive by design: omitting a grant removes it, so write access carries the
        power to unshare. That is why the caller must hold write access to begin with.
        """
        if not await self.can_write(actor, resource_type, resource_id, owner_id=owner_id):
            raise PermissionDeniedError(f'{resource_type}.grants')

        async with self._sessions() as session:
            existing = list(
                (
                    await session.execute(
                        select(AccessGrant).where(
                            AccessGrant.resource_type == resource_type, AccessGrant.resource_id == resource_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing_identities = {(grant.principal_type, grant.principal_id, grant.permission) for grant in existing}

            allowed = await self._filter(session, actor, requested, existing_identities=existing_identities)

            await session.execute(
                delete(AccessGrant).where(
                    AccessGrant.resource_type == resource_type, AccessGrant.resource_id == resource_id
                )
            )
            stored = [
                AccessGrant(
                    resource_type=resource_type,
                    resource_id=resource_id,
                    principal_type=request.principal_type,
                    principal_id=request.principal_id,
                    permission=request.permission,
                )
                for request in allowed
            ]
            session.add_all(stored)
            await session.commit()

        return stored

    async def revoke_all(self, resource_type: str, resource_id: uuid.UUID) -> None:
        """Remove every grant on a resource, for deletion and unsharing."""
        async with self._sessions() as session:
            await session.execute(
                delete(AccessGrant).where(
                    AccessGrant.resource_type == resource_type, AccessGrant.resource_id == resource_id
                )
            )
            await session.commit()

    async def _filter(
        self,
        session: AsyncSession,
        actor: Account,
        requested: Iterable[GrantRequest],
        *,
        existing_identities: set[tuple[PrincipalType, uuid.UUID | None, GrantedPermission]],
    ) -> list[GrantRequest]:
        # Deduplicate first: the same grant twice would make revocation ambiguous, since
        # removing one would leave the access intact.
        unique: dict[tuple[PrincipalType, uuid.UUID | None, GrantedPermission], GrantRequest] = {}
        for request in requested:
            if request.well_formed:
                unique[request.identity] = request

        if actor.role is Role.SYSADMIN:
            return list(unique.values())

        effective = resolve(self._permissions, group_documents=await self._group_documents(session, actor.id))
        shareable = await self._group_ids(session, actor.id)

        allowed: list[GrantRequest] = []
        for identity, request in unique.items():
            # Already on the resource: keep it. An autosave replays the whole set, and
            # dropping what the caller cannot mint would turn an edit into unsharing.
            if identity in existing_identities:
                allowed.append(request)
                continue

            if not check(effective, REQUIRED_PERMISSION[request.principal_type]):
                logger.info(
                    'grant_filtered',
                    actor_id=str(actor.id),
                    reason='permission',
                    principal_type=request.principal_type.value,
                )
                continue

            # A group the caller has no relationship with is not theirs to share to.
            if request.principal_type is PrincipalType.GROUP and request.principal_id not in shareable:
                logger.info('grant_filtered', actor_id=str(actor.id), reason='foreign_group')
                continue

            allowed.append(request)

        return allowed

    # -- helpers ---------------------------------------------------------------

    async def _group_ids(self, session: AsyncSession, account_id: uuid.UUID) -> set[uuid.UUID]:
        rows = (
            await session.execute(select(GroupMember.group_id).where(GroupMember.account_id == account_id))
        ).scalars()
        return set(rows)

    async def _group_documents(self, session: AsyncSession, account_id: uuid.UUID) -> list[dict]:
        rows = (
            await session.execute(
                select(Group.permissions)
                .join(GroupMember, GroupMember.group_id == Group.id)
                .where(GroupMember.account_id == account_id)
            )
        ).scalars()
        return [row or {} for row in rows]


__all__ = ['REQUIRED_PERMISSION', 'GrantRequest', 'GrantService']
