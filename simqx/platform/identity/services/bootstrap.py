"""Claiming the first account, and getting back in when the password is lost.

Both operations exist because the single sysadmin is enforced by the database. That
constraint is what makes P0's role model real, and it is also what makes losing that one
password equivalent to losing the deployment — so the way back has to be built before it
is needed, not improvised during an outage.

The bootstrap is TOCTOU-safe by inversion: insert first, then confirm this really is the
only account, and roll back if it is not. Counting before inserting leaves a window wide
enough for two workers starting together to both pass the check.
"""

import datetime as dt
import secrets
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.config.store import ConfigStore
from simqx.core.errors import ConflictError
from simqx.core.logging import get_logger
from simqx.core.security import passwords
from simqx.core.security.tokens import TokenService
from simqx.platform.identity.models import Account, AccountState, Credential, Role

logger = get_logger(__name__)

#: Length of the one-time setup token printed at first start.
SETUP_TOKEN_BYTES: Final = 32


class BootstrapService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        config: ConfigStore,
        tokens: TokenService,
    ) -> None:
        self._sessions = session_factory
        self._config = config
        self._tokens = tokens

    async def is_claimed(self) -> bool:
        """Whether this deployment has any account at all."""
        async with self._sessions() as session:
            return await self._count(session) > 0

    async def create_sysadmin(self, *, email: str, password: str) -> Account:
        """Claim the deployment.

        Refuses once *any* account exists, not merely once a sysadmin does: a deployment
        that provisioned ordinary users first must not have its sysadmin claimed by
        whoever reaches the setup endpoint.
        """
        await self._check_password(password)

        async with self._sessions() as session:
            account = Account(
                email=email.strip().lower(),
                display_name=email.partition('@')[0],
                role=Role.SYSADMIN,
                state=AccountState.ACTIVE,
            )
            session.add(account)
            try:
                await session.flush()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError('This deployment already has a sysadmin.') from exc

            # Insert first, then confirm. A count taken before the insert races with
            # every other worker running setup at the same moment.
            if await self._count(session) != 1:
                await session.rollback()
                raise ConflictError('This deployment has already been set up.')

            session.add(Credential(account_id=account.id, password_hash=await passwords.hash_password(password)))
            await session.commit()

        logger.info('sysadmin_created', account_id=str(account.id))
        return account

    async def recover_sysadmin(self, *, new_password: str) -> Account:
        """Replace the sysadmin's password, and invalidate everything it held.

        The break-glass path. Recovery is used when control may already have been lost,
        so every existing session is refused afterwards rather than left running.
        """
        await self._check_password(new_password)

        async with self._sessions() as session:
            account = (await session.execute(select(Account).where(Account.role == Role.SYSADMIN))).scalar_one_or_none()
            if account is None:
                raise ConflictError('This deployment has no sysadmin to recover.')

            credential = (
                await session.execute(select(Credential).where(Credential.account_id == account.id))
            ).scalar_one_or_none()
            hashed = await passwords.hash_password(new_password)
            now = dt.datetime.now(dt.UTC)

            if credential is None:
                session.add(Credential(account_id=account.id, password_hash=hashed))
            else:
                credential.password_hash = hashed
                credential.rotated_at = now

            account.tokens_revoked_before = now
            account.state = AccountState.ACTIVE
            await session.commit()

        # Audited at a level an operator will notice: this is the one operation that
        # hands control of a deployment to whoever ran it.
        logger.warning('sysadmin_recovered', account_id=str(account.id))
        return account

    def generate_setup_token(self) -> str:
        """A one-time token printed at first start, for claiming the deployment."""
        return secrets.token_urlsafe(SETUP_TOKEN_BYTES)

    async def _check_password(self, password: str) -> None:
        policy = await self._config.get_many('authentication.password_min_length', 'authentication.password_pattern')
        passwords.check_policy(
            password,
            min_length=policy['authentication.password_min_length'],
            pattern=policy['authentication.password_pattern'] or None,
        )

    async def _count(self, session: AsyncSession) -> int:
        return (await session.execute(select(func.count()).select_from(Account))).scalar_one()


__all__ = ['SETUP_TOKEN_BYTES', 'BootstrapService']
