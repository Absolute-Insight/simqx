"""Administering accounts, and deleting them safely.

Deletion is the operation worth reading first. Domains register a hook that erases what
they hold for a person, hooks run in registration order, and **any failure aborts the
whole deletion**. The case that made this rule was biometric: a voiceprint is special
personal information, and if erasing it fails then the account must not disappear —
because the account is what ties that data to a person and to their consent. Deleting the
account and leaving the data is the worst possible outcome, so the deletion fails instead.

Role and state changes revoke the account's sessions. A live session carries a resolved
role, so without that a demotion or a suspension would take effect whenever a token
happened to expire.
"""

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from typing import Any, Final

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.errors import ConflictError, NotFoundError, ValidationFailedError
from simqx.core.logging import get_logger
from simqx.core.security import passwords
from simqx.platform.identity.models import (
    Account,
    AccountState,
    Credential,
    GroupMember,
    Role,
    SubadminSection,
)
from simqx.platform.identity.permissions import PermissionRegistry, resolve
from simqx.platform.identity.revocation import RevocationStore
from simqx.platform.identity.services.auth import granted_sections, require_section, require_sysadmin

logger = get_logger(__name__)

#: The administrative section that governs account and group administration.
SECTION: Final = 'users'
#: Sections a subadmin may hold. A section nothing enforces would be a switch an
#: administrator believes does something, so this grows with the surfaces that check it.
KNOWN_SECTIONS: Final = frozenset({'users', 'audit'})

DeletionHook = Callable[[uuid.UUID], Any]


class DeletionHooks:
    """What must happen before an account may be deleted.

    Ordered, because a domain may need to run before another. Injected rather than
    module-global (ENGINEERING.md §4), so a test registers its own and the application
    composes the real set at startup.
    """

    def __init__(self) -> None:
        self._hooks: list[tuple[str, DeletionHook]] = []

    def register(self, name: str, hook: DeletionHook) -> None:
        self._hooks.append((name, hook))

    async def run(self, account_id: uuid.UUID) -> None:
        """Run every hook, stopping at the first failure.

        Failures propagate deliberately. The caller has not deleted anything yet, so
        raising here leaves the account — and therefore the data's owner — intact.
        """
        import inspect

        for name, hook in self._hooks:
            try:
                result = hook(account_id)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.error('account_deletion_hook_failed', hook=name, account_id=str(account_id))
                raise

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self._hooks]


class AccountService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        revocations: RevocationStore,
        permissions: PermissionRegistry,
        hooks: DeletionHooks | None = None,
    ) -> None:
        self._sessions = session_factory
        self._revocations = revocations
        self._permissions = permissions
        self._hooks = hooks or DeletionHooks()

    # -- reading ---------------------------------------------------------------

    async def get(self, account_id: uuid.UUID) -> Account:
        async with self._sessions() as session:
            account = await session.get(Account, account_id)
        if account is None:
            raise NotFoundError('account', str(account_id))
        return account

    async def list_accounts(self, actor: Account, *, limit: int = 50, offset: int = 0) -> Sequence[Account]:
        await self._require_users_section(actor)
        async with self._sessions() as session:
            return (
                (
                    await session.execute(
                        select(Account).order_by(Account.created_at, Account.id).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )

    async def effective_permissions(self, account: Account) -> dict[str, Any]:
        """The resolved permission document for an account."""
        from simqx.platform.identity.models import Group

        async with self._sessions() as session:
            documents = (
                (
                    await session.execute(
                        select(Group.permissions)
                        .join(GroupMember, GroupMember.group_id == Group.id)
                        .where(GroupMember.account_id == account.id)
                    )
                )
                .scalars()
                .all()
            )
        return resolve(self._permissions, group_documents=[document or {} for document in documents])

    # -- writing ---------------------------------------------------------------

    async def create(
        self,
        actor: Account,
        *,
        email: str,
        display_name: str,
        password: str | None = None,
        role: Role = Role.USER,
        state: AccountState = AccountState.ACTIVE,
    ) -> Account:
        """Create an account.

        A password is optional: an account may authenticate only through single sign-on,
        and inventing one it can never use would be a credential nobody rotates.
        """
        await self._require_users_section(actor)
        if role is Role.SYSADMIN:
            raise ConflictError('A deployment has exactly one sysadmin; use the handover operation.')

        async with self._sessions() as session:
            account = Account(email=email.strip().lower(), display_name=display_name, role=role, state=state)
            session.add(account)
            try:
                await session.flush()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('An account with that email address already exists.') from exc

            if password is not None:
                session.add(Credential(account_id=account.id, password_hash=await passwords.hash_password(password)))
            await session.commit()

        logger.info('account_created', account_id=str(account.id), actor_id=str(actor.id), role=role.value)
        return account

    async def set_role(self, actor: Account, account_id: uuid.UUID, role: Role) -> Account:
        """Change an account's role, and end its sessions.

        Promotion to sysadmin is not a role change: the database allows exactly one, so
        it is a handover, and this refuses rather than surfacing an integrity error as a
        500.
        """
        await self._require_users_section(actor)

        async with self._sessions() as session:
            account = await self._load(session, account_id)

            if account.role is Role.SYSADMIN and role is not Role.SYSADMIN:
                raise ConflictError('This is the only sysadmin; hand over before demoting.')

            account.role = role
            account.tokens_revoked_before = dt.datetime.now(dt.UTC)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('This deployment already has a sysadmin.') from exc

        logger.info('account_role_changed', account_id=str(account_id), actor_id=str(actor.id), role=role.value)
        return account

    async def set_state(self, actor: Account, account_id: uuid.UUID, state: AccountState) -> Account:
        """Change an account's state, and end its sessions.

        A suspension has to take effect now, not whenever a token happens to expire.
        """
        await self._require_users_section(actor)

        async with self._sessions() as session:
            account = await self._load(session, account_id)
            account.state = state
            account.tokens_revoked_before = dt.datetime.now(dt.UTC)
            await session.commit()

        logger.info('account_state_changed', account_id=str(account_id), actor_id=str(actor.id), state=state.value)
        return account

    async def set_password(self, actor: Account, account_id: uuid.UUID, password: str) -> None:
        """Set an account's password. Self-service or administrative."""
        if actor.id != account_id:
            await self._require_users_section(actor)

        async with self._sessions() as session:
            await self._load(session, account_id)
            credential = (
                await session.execute(select(Credential).where(Credential.account_id == account_id))
            ).scalar_one_or_none()
            hashed = await passwords.hash_password(password)

            if credential is None:
                session.add(Credential(account_id=account_id, password_hash=hashed))
            else:
                credential.password_hash = hashed
                credential.rotated_at = dt.datetime.now(dt.UTC)
            await session.commit()

        logger.info('account_password_changed', account_id=str(account_id), actor_id=str(actor.id))

    async def grant_section(self, actor: Account, account_id: uuid.UUID, section: str) -> None:
        """Give a subadmin an administrative section.

        Sysadmin only, and not negotiable: a subadmin who could grant sections could
        grant themselves every section, which would make the distinction decorative.
        """
        require_sysadmin(actor)
        if section not in KNOWN_SECTIONS:
            raise ValidationFailedError(f'Unknown administrative section {section!r}.')

        async with self._sessions() as session:
            account = await self._load(session, account_id)
            if account.role is not Role.SUBADMIN:
                raise ConflictError('Only a subadmin holds administrative sections.')

            existing = (
                await session.execute(
                    select(SubadminSection).where(
                        SubadminSection.account_id == account_id, SubadminSection.section == section
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(SubadminSection(account_id=account_id, section=section))
                account.tokens_revoked_before = dt.datetime.now(dt.UTC)
                await session.commit()

        logger.info('subadmin_section_granted', account_id=str(account_id), section=section)

    async def revoke_section(self, actor: Account, account_id: uuid.UUID, section: str) -> None:
        require_sysadmin(actor)
        async with self._sessions() as session:
            await session.execute(
                delete(SubadminSection).where(
                    SubadminSection.account_id == account_id, SubadminSection.section == section
                )
            )
            account = await self._load(session, account_id)
            account.tokens_revoked_before = dt.datetime.now(dt.UTC)
            await session.commit()

        logger.info('subadmin_section_revoked', account_id=str(account_id), section=section)

    async def delete(self, actor: Account, account_id: uuid.UUID) -> None:
        """Delete an account, fail-closed.

        Hooks run first and any failure aborts. See the module docstring: erasing the
        account while its data survives is the outcome this ordering exists to prevent.
        """
        await self._require_users_section(actor)

        async with self._sessions() as session:
            account = await self._load(session, account_id)
            if account.role is Role.SYSADMIN:
                raise ConflictError('The sysadmin cannot be deleted; hand over first.')
            if account.id == actor.id:
                raise ConflictError('An account cannot delete itself.')

        # Outside the transaction, and before it: a hook talks to other stores, and it
        # must not run inside a transaction that could still roll back underneath it.
        await self._hooks.run(account_id)

        async with self._sessions() as session:
            account = await self._load(session, account_id)
            await session.delete(account)
            await session.commit()

        logger.info('account_deleted', account_id=str(account_id), actor_id=str(actor.id), hooks=self._hooks.names)

    # -- helpers ---------------------------------------------------------------

    async def _load(self, session: AsyncSession, account_id: uuid.UUID) -> Account:
        account = await session.get(Account, account_id)
        if account is None:
            raise NotFoundError('account', str(account_id))
        return account

    async def _require_users_section(self, actor: Account) -> None:
        async with self._sessions() as session:
            granted = await granted_sections(session, actor)
        require_section(actor, SECTION, granted=granted)

    async def count(self) -> int:
        async with self._sessions() as session:
            return (await session.execute(select(func.count()).select_from(Account))).scalar_one()


__all__ = ['KNOWN_SECTIONS', 'SECTION', 'AccountService', 'DeletionHook', 'DeletionHooks']
