"""Signing in, signing out, and resolving who is calling.

The sign-in path is written so that every failure looks the same from outside: no
account, wrong password, disabled account and pending account all produce one error
after the same amount of work. Anything else is an account-enumeration oracle, and
a login form is the most probed surface a deployment has.
"""

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from simqx.core.config.store import ConfigStore
from simqx.core.errors import AuthenticationRequiredError, PermissionDeniedError
from simqx.core.logging import get_logger
from simqx.core.security import passwords
from simqx.core.security.tokens import TokenClaims, TokenService
from simqx.platform.identity.models import Account, AccountState, Credential, Role
from simqx.platform.identity.ratelimit import SigninRateLimiter
from simqx.platform.identity.revocation import RevocationStore

logger = get_logger(__name__)

#: The cookie the browser holds. httpOnly on every path that sets it, including the
#: OIDC callback — the inherited system left that one readable by JavaScript so the
#: frontend could pick the token up after a redirect, which turned any script
#: injection into full session theft.
SESSION_COOKIE: Final = 'simqx_session'


@dataclass(frozen=True, slots=True)
class Session:
    """A freshly issued session."""

    token: str
    account: Account
    expires_at: dt.datetime | None


class AuthService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        tokens: TokenService,
        revocations: RevocationStore,
        config: ConfigStore,
        limiter: SigninRateLimiter | None = None,
    ) -> None:
        self._sessions = session_factory
        self._tokens = tokens
        self._revocations = revocations
        self._config = config
        self._limiter = limiter or SigninRateLimiter()

    async def sign_in(self, *, email: str, password: str, address: str | None = None) -> Session:
        """Authenticate by password.

        The order matters. Rate limiting comes first so a flood is cheap to refuse.
        Verification then runs whether or not an account was found, against a
        placeholder hash if not, so the response takes the same time either way.
        """
        limits = await self._config.get_many(
            'authentication.signin_attempts_per_email',
            'authentication.signin_attempts_per_address',
            'authentication.signin_attempt_window_seconds',
        )
        self._limiter.check(
            email=email,
            address=address,
            email_limit=limits['authentication.signin_attempts_per_email'],
            address_limit=limits['authentication.signin_attempts_per_address'],
            window_seconds=limits['authentication.signin_attempt_window_seconds'],
        )

        async with self._sessions() as session:
            account = (
                await session.execute(
                    select(Account).options(selectinload(Account.credential)).where(Account.email == email)
                )
            ).scalar_one_or_none()

            stored = account.credential.password_hash if account and account.credential else None
            matched = await passwords.verify_password(password, stored)

            usable = account is not None and account.state is AccountState.ACTIVE
            if not (matched and usable):
                # One error for every cause. The log line distinguishes them for an
                # operator; the response does not, for anyone else.
                logger.info(
                    'signin_failed',
                    reason='credentials' if account is None or not matched else f'state:{account.state}',
                    email_domain=email.rpartition('@')[2],
                )
                raise AuthenticationRequiredError('Incorrect email address or password.')

            assert account is not None  # narrowed by `usable`
            issued_at = dt.datetime.now(dt.UTC)
            token = self._tokens.issue(account.id, issued_at=issued_at)
            expires_at = issued_at + self._tokens.lifetime if self._tokens.lifetime else None

        self._limiter.clear(email=email, address=address)
        logger.info('signin_succeeded', account_id=str(account.id), method='password')
        return Session(token=token, account=account, expires_at=expires_at)

    async def sign_out(self, claims: TokenClaims) -> None:
        """Revoke this session, durably.

        Idempotent, and it does not depend on a cache being present: a signed-out
        token must be refused even if every cache in the deployment is cold.
        """
        await self._revocations.revoke_token(
            claims.token_id, claims.account_id, reason='signout', expires_at=claims.expires_at
        )
        logger.info('signout', account_id=str(claims.account_id))

    async def resolve(self, token: str) -> tuple[Account, TokenClaims]:
        """Turn a raw token into the account making the request.

        Usable outside the HTTP dependency chain: the realtime gateway calls this
        during a WebSocket handshake, so the rules cannot drift between transports.
        """
        claims = self._tokens.decode(token)

        async with self._sessions() as session:
            account = await session.get(Account, claims.account_id)

        if account is None:
            # The account was deleted while a valid token was outstanding.
            raise AuthenticationRequiredError()

        if await self._revocations.is_revoked(claims.token_id, account=account, issued_at=claims.issued_at):
            raise AuthenticationRequiredError()

        return account, claims

    async def revoke_account_sessions(self, account_id: uuid.UUID, *, reason: str) -> None:
        """Invalidate everything an account holds. Used on role and state changes."""
        await self._revocations.revoke_all_for_account(account_id, reason=reason)


def require_active(account: Account) -> Account:
    """Reject an account that exists but may not act.

    A pending or disabled account is authenticated — we know who it is — but not
    authorised, so this is a 403 and not a 401. Retrying with better credentials
    would not help.
    """
    if account.state is not AccountState.ACTIVE:
        raise PermissionDeniedError(f'account.state:{account.state}')
    return account


def require_sysadmin(account: Account) -> Account:
    """The customisation and extensibility surfaces, reachable by one account only.

    A subadmin holding every section still fails here. That is P0's governing rule
    and P0 verification check 5, and it is why sections cannot express this.
    """
    require_active(account)
    if account.role is not Role.SYSADMIN:
        raise PermissionDeniedError('role:sysadmin')
    return account


def require_section(account: Account, section: str, *, granted: set[str]) -> Account:
    """An administrative section, reachable by the sysadmin or a granted subadmin."""
    require_active(account)
    if account.role is Role.SYSADMIN:
        return account
    if account.role is Role.SUBADMIN and section in granted:
        return account
    raise PermissionDeniedError(f'admin.{section}')


async def granted_sections(session: AsyncSession, account: Account) -> set[str]:
    """The sections a subadmin holds.

    Read from rows rather than from the permission document, because the document
    merges most-permissively across a member's groups and would let group membership
    confer administrative reach.
    """
    if account.role is Role.SYSADMIN:
        return set()
    from simqx.platform.identity.models import SubadminSection

    rows = (
        await session.execute(select(SubadminSection.section).where(SubadminSection.account_id == account.id))
    ).scalars()
    return set(rows)


async def load_credential(session: AsyncSession, account_id: uuid.UUID) -> Credential | None:
    return (await session.execute(select(Credential).where(Credential.account_id == account_id))).scalar_one_or_none()


__all__ = [
    'SESSION_COOKIE',
    'AuthService',
    'Session',
    'granted_sections',
    'load_credential',
    'require_active',
    'require_section',
    'require_sysadmin',
]
