"""SCIM 2.0 provisioning, as much of it as SIMQX implements.

An identity provider drives this to create, update, deactivate and delete accounts without
anyone signing in. Three rules matter more than the wire format:

**The active flag maps to state, never to role.** A routine directory sync must not be able
to strip an administrator: the inherited system had to add exactly this guard after a sync
locked an instance out of its own administration. Roles change through the administrative
API, by a person, on purpose.

**Deprovisioning is the fail-closed deletion path.** The same hooks run, and the same
failure aborts — a provider removing a user must not leave that person's data behind.

**A refused filter is an error, not an empty filter.** See `filters`.
"""

import datetime as dt
import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from simqx.core.config.store import ConfigStore
from simqx.core.errors import AuthenticationRequiredError, ConflictError, FeatureDisabledError, NotFoundError
from simqx.core.logging import get_logger
from simqx.platform.identity.models import Account, AccountState, Group, GroupMember, Role
from simqx.platform.identity.scim import filters
from simqx.platform.identity.services.accounts import DeletionHooks

logger = get_logger(__name__)

#: Attributes this implementation can filter on. Anything else is refused by name, so a
#: provider learns what to send rather than receiving a wrong answer.
FILTERABLE: Final = frozenset({'userName', 'externalId', 'displayName'})
MAX_PAGE_SIZE: Final = 100
DEFAULT_PAGE_SIZE: Final = 50


@dataclass(frozen=True, slots=True)
class Page:
    """One page of results, in the shape the specification's list response needs."""

    resources: Sequence[Any]
    total: int
    start_index: int
    items_per_page: int


class ScimService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        config: ConfigStore,
        hooks: DeletionHooks | None = None,
    ) -> None:
        self._sessions = session_factory
        self._config = config
        self._hooks = hooks or DeletionHooks()

    # -- access ----------------------------------------------------------------

    async def authenticate(self, presented: str | None) -> None:
        """Check the provisioning token.

        Compared in constant time, because a token compared with `==` leaks its length and
        its leading bytes to anyone willing to measure. The feature being off is a 404, so a
        deployment that does not use SCIM does not advertise that it could.
        """
        settings = await self._config.get_many('identity.scim_enabled', 'identity.scim_token')
        if not settings['identity.scim_enabled']:
            raise FeatureDisabledError('provisioning')

        expected = str(settings['identity.scim_token'] or '')
        if not expected:
            # Enabled with no token would otherwise mean "anyone may provision".
            logger.warning('scim_enabled_without_token')
            raise AuthenticationRequiredError()

        if not presented or not secrets.compare_digest(presented, expected):
            raise AuthenticationRequiredError()

    # -- users -----------------------------------------------------------------

    async def list_users(
        self, *, filter_expression: str | None = None, start_index: int = 1, count: int | None = None
    ) -> Page:
        # Clamped per RFC 7644: a start index below one is one, and a page size is bounded
        # so a provider cannot ask for the whole directory in a single response.
        start = max(1, start_index)
        size = min(max(0, count if count is not None else DEFAULT_PAGE_SIZE), MAX_PAGE_SIZE)

        statement = select(Account)
        if filter_expression:
            statement = statement.where(self._condition(filter_expression))

        async with self._sessions() as session:
            total = (await session.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
            rows = (
                (
                    await session.execute(
                        statement.order_by(Account.created_at, Account.id).offset(start - 1).limit(size)
                    )
                )
                .scalars()
                .all()
            )

        return Page(resources=rows, total=total, start_index=start, items_per_page=len(rows))

    async def get_user(self, account_id: uuid.UUID) -> Account:
        async with self._sessions() as session:
            account = await session.get(Account, account_id)
        if account is None:
            raise NotFoundError('user', str(account_id))
        return account

    async def create_user(
        self,
        *,
        user_name: str,
        display_name: str | None = None,
        external_id: str | None = None,
        active: bool = True,
    ) -> Account:
        async with self._sessions() as session:
            account = Account(
                email=user_name.strip().lower(),
                display_name=display_name or user_name.partition('@')[0],
                # Always an ordinary user. A provisioning system describes people, not
                # authority: roles are granted through the administrative API, by a person.
                role=Role.USER,
                state=AccountState.ACTIVE if active else AccountState.PENDING,
                scim_external_id=external_id,
            )
            session.add(account)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('A user with that identifier already exists.') from exc

        logger.info('scim_user_created', account_id=str(account.id), source='scim')
        return account

    async def replace_user(
        self,
        account_id: uuid.UUID,
        *,
        user_name: str | None = None,
        display_name: str | None = None,
        external_id: str | None = None,
        active: bool | None = None,
    ) -> Account:
        async with self._sessions() as session:
            account = await self._load(session, account_id)

            if user_name is not None:
                account.email = user_name.strip().lower()
            if display_name is not None:
                account.display_name = display_name
            if external_id is not None:
                account.scim_external_id = external_id
            if active is not None:
                self._apply_active(account, active=active)

            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('Another user already has that identifier.') from exc

        logger.info('scim_user_replaced', account_id=str(account_id), source='scim')
        return account

    async def patch_user(self, account_id: uuid.UUID, operations: Sequence[dict[str, Any]]) -> Account:
        """Apply a patch document.

        Only the paths this implementation understands are applied; an unknown path is
        refused rather than ignored, because a provider that believes it disabled someone
        needs to hear otherwise.
        """
        async with self._sessions() as session:
            account = await self._load(session, account_id)

            for operation in operations:
                verb = str(operation.get('op', '')).lower()
                if verb not in {'replace', 'add'}:
                    raise ConflictError(f'The {verb!r} patch operation is not supported.')

                path = str(operation.get('path') or '').lower()
                value = operation.get('value')

                match path:
                    case 'active':
                        self._apply_active(account, active=_as_bool(value))
                    case 'displayname':
                        account.display_name = str(value)
                    case 'username':
                        account.email = str(value).strip().lower()
                    case 'externalid':
                        account.scim_external_id = str(value)
                    case '':
                        # A path-less replace carries a partial resource.
                        for attribute, item in (value or {}).items():
                            if attribute.lower() == 'active':
                                self._apply_active(account, active=_as_bool(item))
                            elif attribute.lower() == 'displayname':
                                account.display_name = str(item)
                    case _:
                        raise ConflictError(f'The patch path {path!r} is not supported.')

            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('Another user already has that identifier.') from exc

        logger.info('scim_user_patched', account_id=str(account_id), source='scim')
        return account

    async def delete_user(self, account_id: uuid.UUID) -> None:
        """Deprovision, through the same fail-closed path as any other deletion.

        The hooks that erase a person's data run first, and any failure aborts. A provider
        removing a user must not leave their data behind — which is the whole reason the
        deletion path is ordered this way.
        """
        async with self._sessions() as session:
            account = await self._load(session, account_id)
            if account.role is Role.SYSADMIN:
                raise ConflictError('The sysadmin cannot be deprovisioned.')

        await self._hooks.run(account_id)

        async with self._sessions() as session:
            account = await self._load(session, account_id)
            await session.delete(account)
            await session.commit()

        logger.info('scim_user_deleted', account_id=str(account_id), source='scim')

    def _apply_active(self, account: Account, *, active: bool) -> None:
        """Map the active flag onto state, and never onto role.

        The guard that matters: a routine directory sync must not be able to strip an
        administrator. The inherited system added exactly this after a sync locked an
        instance out of its own administration.
        """
        if account.role in {Role.SYSADMIN, Role.SUBADMIN}:
            logger.info(
                'scim_active_flag_ignored_for_administrator',
                account_id=str(account.id),
                role=account.role.value,
            )
            if not active:
                return

        account.state = AccountState.ACTIVE if active else AccountState.PENDING
        if not active:
            # A deactivated account must stop working now, not when its token expires.
            account.tokens_revoked_before = dt.datetime.now(dt.UTC)

    # -- groups ----------------------------------------------------------------

    async def list_groups(self, *, filter_expression: str | None = None) -> Page:
        statement = select(Group)
        if filter_expression:
            statement = statement.where(self._group_condition(filter_expression))

        async with self._sessions() as session:
            total = (await session.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
            rows = (await session.execute(statement.order_by(Group.name))).scalars().all()

        return Page(resources=rows, total=total, start_index=1, items_per_page=len(rows))

    async def create_group(self, *, display_name: str, member_ids: Sequence[uuid.UUID] = ()) -> Group:
        async with self._sessions() as session:
            group = Group(name=display_name.strip(), description='')
            session.add(group)
            try:
                await session.flush()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('A group with that name already exists.') from exc

            for account_id in member_ids:
                session.add(GroupMember(group_id=group.id, account_id=account_id))
            await session.commit()

        logger.info('scim_group_created', group_id=str(group.id), members=len(member_ids), source='scim')
        return group

    async def set_group_members(self, group_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> Group:
        """Replace a group's membership, reporting the difference.

        The counts are logged rather than the identities: an audit record of who is in which
        group is a record about people, and the trail keeps counts (ENGINEERING.md §6).
        """
        wanted = set(member_ids)

        async with self._sessions() as session:
            group = await self._load_group(session, group_id)
            current = set(
                (
                    await session.execute(select(GroupMember.account_id).where(GroupMember.group_id == group_id))
                ).scalars()
            )

            for account_id in wanted - current:
                session.add(GroupMember(group_id=group_id, account_id=account_id))
            for account_id in current - wanted:
                membership = (
                    await session.execute(
                        select(GroupMember).where(
                            GroupMember.group_id == group_id, GroupMember.account_id == account_id
                        )
                    )
                ).scalar_one_or_none()
                if membership is not None:
                    await session.delete(membership)

            await session.commit()

        logger.info(
            'scim_group_members_replaced',
            group_id=str(group_id),
            added=len(wanted - current),
            removed=len(current - wanted),
            source='scim',
        )
        return group

    async def delete_group(self, group_id: uuid.UUID) -> None:
        async with self._sessions() as session:
            group = await self._load_group(session, group_id)
            await session.delete(group)
            await session.commit()
        logger.info('scim_group_deleted', group_id=str(group_id), source='scim')

    # -- filters ---------------------------------------------------------------

    def _condition(self, expression: str) -> ColumnElement[bool]:
        node = filters.parse(expression)
        self._check_attributes(node)
        return self._to_sql(node, mapping={'username': Account.email, 'externalid': Account.scim_external_id})

    def _group_condition(self, expression: str) -> ColumnElement[bool]:
        node = filters.parse(expression)
        self._check_attributes(node)
        return self._to_sql(node, mapping={'displayname': Group.name})

    def _check_attributes(self, node: filters.Filter) -> None:
        unknown = {name for name in filters.attributes(node) if name not in FILTERABLE}
        if unknown:
            raise filters.InvalidFilterError(
                f'Cannot filter on {", ".join(sorted(unknown))}; supported attributes are '
                f'{", ".join(sorted(FILTERABLE))}.'
            )

    def _to_sql(
        self, node: filters.Filter, *, mapping: Mapping[str, InstrumentedAttribute[Any]]
    ) -> ColumnElement[bool]:
        from sqlalchemy import and_, or_

        match node:
            case filters.Equals(attribute=attribute, value=value):
                column = mapping.get(attribute.lower())
                if column is None:
                    raise filters.InvalidFilterError(f'Cannot filter this resource on {attribute}.')
                return column == value
            case filters.And(left=left, right=right):
                return and_(self._to_sql(left, mapping=mapping), self._to_sql(right, mapping=mapping))
            case filters.Or(left=left, right=right):
                return or_(self._to_sql(left, mapping=mapping), self._to_sql(right, mapping=mapping))
        raise filters.InvalidFilterError('Unsupported filter.')  # pragma: no cover

    # -- helpers ---------------------------------------------------------------

    async def _load(self, session: AsyncSession, account_id: uuid.UUID) -> Account:
        account = await session.get(Account, account_id)
        if account is None:
            raise NotFoundError('user', str(account_id))
        return account

    async def _load_group(self, session: AsyncSession, group_id: uuid.UUID) -> Group:
        group = await session.get(Group, group_id)
        if group is None:
            raise NotFoundError('group', str(group_id))
        return group


def _as_bool(value: Any) -> bool:
    """Providers send the active flag as a boolean or as its string spelling."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {'true', '1', 'yes'}


__all__ = ['DEFAULT_PAGE_SIZE', 'FILTERABLE', 'MAX_PAGE_SIZE', 'Page', 'ScimService']
