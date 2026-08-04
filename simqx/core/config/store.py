"""Reading and writing configuration.

The runtime behaviour here is carried deliberately from SIM's configuration system,
which earned each property in production:

**One snapshot per process.** There are hundreds of read sites and some sit inside
streaming loops, so a read must not be a query. The whole table is small, so it is
cached whole. ``None`` means cold and ``{}`` is a legitimate warm state — conflating
them makes every read on a fresh installation re-query.

**Copies on read.** A caller that mutates a returned list must not poison every
later reader in the process.

**Invalidation that cannot fail a write.** A committed write drops the local
snapshot and notifies peers. If that notification fails, the write still stands: a
peer serving stale configuration until its next write is far better than refusing
an administrator's save because a cache could not be told.

**Seeding that tolerates a race.** Every worker seeds at startup, so the insert is
conflict-tolerant and the loser reports zero rather than crashing the boot.

**A lock for read-modify-write.** Two administrators editing one document must not
lose an edit.
"""

import asyncio
import base64
import hashlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Any, Final

import msgspec
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.config.models import ConfigEntry
from simqx.core.config.registry import Registry
from simqx.core.logging import get_logger

logger = get_logger(__name__)

INVALIDATION_CHANNEL: Final = 'simqx:config:invalidate'
# Marker prefix on an encrypted value, and the placeholder an export shows in
# place of one. Neither is a credential; both are literals the code matches on.
SECRET_PREFIX: Final = 'enc:v1:'  # noqa: S105
MASKED_SECRET: Final = '<secret>'  # noqa: S105


class ImportResult(msgspec.Struct, frozen=True):
    """What an import applied, and what it declined to.

    Skipped keys are named rather than silently dropped, and a bad key does not
    abort the restore: disaster recovery must not be held hostage by a handful of
    stale or unknown entries.
    """

    applied: list[str]
    skipped: list[str]


class ConfigStore:
    """Database-backed configuration with a process-wide snapshot cache."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        registry: Registry,
        *,
        secret_key: str,
        publish: Callable[[str], None] | None = None,
    ) -> None:
        self._sessions = session_factory
        self._registry = registry
        self._fernet = Fernet(_derive_key(secret_key))
        self._publish = publish
        self._snapshot: dict[str, Any] | None = None
        self._lock = asyncio.Lock()
        self.query_count = 0

    # -- reading ----------------------------------------------------------

    async def get(self, name: str) -> Any:
        key = self._registry.get(name)
        snapshot = await self._load()
        if name not in snapshot:
            return deepcopy(key.default)
        return deepcopy(snapshot[name])

    async def get_many(self, *names: str) -> dict[str, Any]:
        return {name: await self.get(name) for name in names}

    async def get_namespace(self, prefix: str) -> dict[str, Any]:
        keys = self._registry.by_namespace(prefix)
        return {key.name: await self.get(key.name) for key in keys}

    async def _load(self) -> dict[str, Any]:
        # `is not None` rather than a truth test: an empty table is warm, not cold.
        if self._snapshot is not None:
            return self._snapshot

        async with self._lock:
            if self._snapshot is not None:  # another waiter loaded it
                return self._snapshot

            async with self._sessions() as session:
                self.query_count += 1
                rows = (await session.execute(select(ConfigEntry))).scalars().all()

            snapshot: dict[str, Any] = {}
            for row in rows:
                if row.key not in self._registry:
                    # A key the registry no longer declares: keep the row (an
                    # operator may be mid-rename) but do not serve it.
                    continue
                snapshot[row.key] = self._decode(row.key, row.value)
            self._snapshot = snapshot
            return snapshot

    def _decode(self, name: str, raw: Any) -> Any:
        key = self._registry.get(name)
        if key.secret and isinstance(raw, str) and raw.startswith(SECRET_PREFIX):
            raw = self._decrypt(raw)
        try:
            return msgspec.convert(raw, key.type, strict=False)
        except msgspec.ValidationError, TypeError:
            # A stored value that no longer satisfies its type (a registry change,
            # a hand-edited row) must not take down every read of the table.
            logger.warning('config_value_invalid', config_key=name)
            return deepcopy(key.default)

    # -- writing ----------------------------------------------------------

    async def set(self, name: str, value: Any) -> None:
        coerced = self._registry.validate(name, value)
        stored = self._encode(name, coerced)

        async with self._sessions() as session:
            await session.execute(
                pg_insert(ConfigEntry)
                .values(key=name, value=stored)
                .on_conflict_do_update(
                    index_elements=[ConfigEntry.key], set_={'value': stored, 'updated_at': text('now()')}
                )
            )
            await session.commit()

        self.invalidate()
        self._notify_peers()

    def _encode(self, name: str, value: Any) -> Any:
        key = self._registry.get(name)
        plain = msgspec.to_builtins(value)
        if key.secret:
            return self._encrypt(plain if isinstance(plain, str) else msgspec.json.encode(plain).decode())
        return plain

    @property
    def notifies_peers(self) -> bool:
        """Whether a write reaches other workers.

        False on a single-worker deployment, where there are no peers and nothing is
        lost. What it must never be is False on a *multi*-worker one — that is a
        write on one worker that every other worker keeps serving stale, and `Env`
        refuses more than one worker without a shared store for this reason.
        """
        return self._publish is not None

    def invalidate(self) -> None:
        """Drop the local snapshot. Called on write and on a peer's notification."""
        self._snapshot = None

    def _notify_peers(self) -> None:
        if self._publish is None:
            return
        try:
            self._publish(INVALIDATION_CHANNEL)
        except Exception:
            # Never fail a committed write because peers could not be told.
            logger.warning('config_invalidation_publish_failed', channel=INVALIDATION_CHANNEL)

    # -- seeding, import, export ------------------------------------------

    async def seed(self) -> list[str]:
        """Insert rows for keys that have none. Database values always win.

        Conflict-tolerant because every worker runs this at startup; the true
        inserted count is reported so a losing worker reports zero rather than
        crashing.
        """
        inserted: list[str] = []
        async with self._sessions() as session:
            for key in self._registry:
                result = await session.execute(
                    pg_insert(ConfigEntry)
                    .values(key=key.name, value=self._encode(key.name, key.default))
                    .on_conflict_do_nothing(index_elements=[ConfigEntry.key])
                    .returning(ConfigEntry.key)
                )
                if result.scalar_one_or_none() is not None:
                    inserted.append(key.name)
            await session.commit()

        self.invalidate()
        return inserted

    async def export_all(self) -> dict[str, Any]:
        """Everything stored, with secrets masked.

        Not filtered by what this host can run: a backup records what the
        administrator configured, not what one machine happens to support.
        Secrets are masked because a plaintext credential must not travel in a
        backup file.
        """
        snapshot = await self._load()
        exported: dict[str, Any] = {}
        for name, value in snapshot.items():
            exported[name] = MASKED_SECRET if self._registry.get(name).secret else msgspec.to_builtins(value)
        return exported

    async def import_all(self, payload: dict[str, Any]) -> ImportResult:
        """Upsert what is valid, name what is not, and never abort the restore."""
        applied: list[str] = []
        skipped: list[str] = []
        for name, value in payload.items():
            if name not in self._registry or value == MASKED_SECRET:
                skipped.append(name)
                continue
            try:
                await self.set(name, value)
            except Exception:
                skipped.append(name)
            else:
                applied.append(name)
        return ImportResult(applied=applied, skipped=skipped)

    # -- read-modify-write ------------------------------------------------

    @asynccontextmanager
    async def locked_update(self, name: str) -> AsyncIterator[tuple[Any, Callable[[Any], None]]]:
        """Hold a row lock across a read-modify-write.

        Yields the current value and a function that stages the new one. An
        exception inside the block discards the staged write, so a caller that
        changes its mind leaves nothing behind.
        """
        key = self._registry.get(name)
        staged: list[Any] = []

        async with self._sessions() as session:
            row = (
                await session.execute(select(ConfigEntry).where(ConfigEntry.key == name).with_for_update())
            ).scalar_one_or_none()
            current = self._decode(name, row.value) if row is not None else deepcopy(key.default)

            yield current, staged.append

            if staged:
                stored = self._encode(name, self._registry.validate(name, staged[-1]))
                await session.execute(
                    pg_insert(ConfigEntry)
                    .values(key=name, value=stored)
                    .on_conflict_do_update(
                        index_elements=[ConfigEntry.key], set_={'value': stored, 'updated_at': text('now()')}
                    )
                )
                await session.commit()
                self.invalidate()
                self._notify_peers()

    # -- secrets ----------------------------------------------------------

    def _encrypt(self, value: str) -> str:
        return SECRET_PREFIX + self._fernet.encrypt(value.encode()).decode()

    def _decrypt(self, value: str) -> str:
        token = value.removeprefix(SECRET_PREFIX).encode()
        try:
            return self._fernet.decrypt(token).decode()
        except InvalidToken:
            # A value written under a rotated key. Report it and fall through to the
            # default rather than raising on every read of the table.
            logger.warning('config_secret_undecryptable')
            return ''


def _derive_key(secret: str) -> bytes:
    """Derive a Fernet key from the application secret.

    Fernet needs 32 url-safe base64 bytes; the application secret is an arbitrary
    string, so it is hashed rather than required to be in that shape.
    """
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())


__all__ = ['INVALIDATION_CHANNEL', 'MASKED_SECRET', 'SECRET_PREFIX', 'ConfigStore', 'ImportResult']
