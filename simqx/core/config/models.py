"""The configuration table.

One row per key. A single-row blob would make every write a read-modify-write over
the whole configuration, which is how concurrent administrators lose each other's
edits; per-key rows let a write lock exactly what it changes.
"""

from typing import Any

from sqlalchemy import JSON, DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simqx.core.db import Base


class ConfigEntry(Base):
    """A single configuration value, addressed by its dotted key.

    JSON column, justified (ENGINEERING.md §5): the registry declares a different
    Python type per key — booleans, strings, integers, lists, nested documents such
    as the permission tree — so no typed column can hold them all. Values are
    validated against the registered msgspec type on write, so the schema lives in
    the registry rather than being absent.
    """

    __tablename__ = 'config_entry'

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON().with_variant(JSONB(), 'postgresql'), nullable=False)
    updated_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        # The value is deliberately absent: secret-flagged keys hold credentials,
        # and a repr reaches logs and tracebacks.
        return f'ConfigEntry(key={self.key!r})'


__all__ = ['ConfigEntry']
