"""Whether a token has been revoked.

The durable answer lives in PostgreSQL. The inherited system kept revocations in
Redis alone and degraded silently when Redis was absent, which meant signing out
left the token valid until it expired and nothing anywhere said so. Valkey is welcome
as a cache in front of this, because the check runs on every authenticated request —
but it is a cache, and losing it costs latency rather than correctness.

Two mechanisms, because they answer different questions:

*Per-token* revocation names one session, so signing out of a laptop does not sign
out of a phone.

*Per-account* revocation names an instant: every token issued at or before it is
refused. That is what a role change, a suspension, or an OIDC back-channel logout
needs, since none of them know which tokens exist.
"""

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any, Final, cast

from sqlalchemy import CursorResult, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.logging import get_logger
from simqx.platform.identity.models import Account, SessionRevocation

logger = get_logger(__name__)

#: How long a cached "not revoked" answer may be trusted. Short, because the cost of
#: a stale negative is that a revoked token keeps working for that long.
CACHE_TTL_SECONDS: Final = 30


class RevocationStore:
    """Reads and writes revocations, with an optional in-front cache."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cache: dict[str, tuple[bool, float]] | None = None,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self._sessions = session_factory
        # A plain dict is the process-local cache; P2 replaces it with Valkey so the
        # answer is shared. Injected rather than global, per ENGINEERING.md §4.
        self._cache = cache if cache is not None else {}
        self._now = clock or (lambda: dt.datetime.now(dt.UTC))

    async def revoke_token(
        self, token_id: str, account_id: uuid.UUID, *, reason: str, expires_at: dt.datetime | None = None
    ) -> None:
        """Revoke one session. Idempotent: signing out twice is not an error."""
        async with self._sessions() as session:
            await session.execute(
                pg_insert(SessionRevocation)
                .values(token_id=token_id, account_id=account_id, reason=reason, expires_at=expires_at)
                .on_conflict_do_nothing(index_elements=[SessionRevocation.token_id])
            )
            await session.commit()
        self._cache.pop(token_id, None)

    async def revoke_all_for_account(self, account_id: uuid.UUID, *, reason: str) -> None:
        """Refuse every token this account already holds.

        Stamps an instant rather than enumerating tokens, because the tokens are not
        ours to enumerate — they are held by clients.
        """
        stamped = self._now()
        async with self._sessions() as session:
            account = await session.get(Account, account_id)
            if account is None:
                return
            account.tokens_revoked_before = stamped
            await session.commit()
        logger.info('account_tokens_revoked', account_id=str(account_id), reason=reason)

    async def is_revoked(self, token_id: str, *, account: Account, issued_at: dt.datetime) -> bool:
        """Whether this token may no longer be used.

        The account-level check comes first because it needs no query: the timestamp
        is already on the account row that authentication just loaded.
        """
        cutoff = account.tokens_revoked_before
        if cutoff is not None and issued_at <= cutoff:
            return True

        cached = self._cache.get(token_id)
        now = self._now().timestamp()
        if cached is not None and cached[1] > now:
            return cached[0]

        async with self._sessions() as session:
            found = (
                await session.execute(select(SessionRevocation.token_id).where(SessionRevocation.token_id == token_id))
            ).scalar_one_or_none()

        revoked = found is not None
        self._cache[token_id] = (revoked, now + CACHE_TTL_SECONDS)
        return revoked

    async def prune(self, *, before: dt.datetime | None = None) -> int:
        """Delete revocations for tokens that have expired anyway.

        A revocation outlives its usefulness the moment the token would have expired;
        keeping it forever grows a table nothing reads.
        """
        from sqlalchemy import delete

        cutoff = before or self._now()
        async with self._sessions() as session:
            result = await session.execute(
                delete(SessionRevocation).where(
                    SessionRevocation.expires_at.is_not(None), SessionRevocation.expires_at < cutoff
                )
            )
            await session.commit()
        # `execute` is typed to return a plain Result; a DML statement always yields the
        # cursor-backed subclass, and `rowcount` lives there.
        return cast(CursorResult[Any], result).rowcount or 0


__all__ = ['CACHE_TTL_SECONDS', 'RevocationStore']
