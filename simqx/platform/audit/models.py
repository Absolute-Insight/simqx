"""The audit table.

Queryable, in PostgreSQL. The inherited system published its domain events to webhooks and
to plugins and wrote its HTTP audit to a log file, which means answering "who disabled this
account, and when" required grepping whatever log rotation had kept. A compliance question
should be a query.

Both planes write here: the request-level trail (who called what, and what came back) and
the domain trail (what actually changed). They are different questions and both get asked.
"""

import uuid
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from simqx.core.db import Base, UuidPrimaryKeyMixin
from simqx.platform.identity.models import Account


class AuditEvent(UuidPrimaryKeyMixin, Base):
    """One recorded event.

    No update timestamp and no update path: an audit record that can be edited is not an
    audit record. Rows are only ever inserted, and only ever removed by retention.
    """

    __tablename__ = 'audit_event'
    __table_args__ = (
        # The three questions the trail is actually asked: what happened lately, what has
        # this person done, and what has been done to this thing.
        Index('ix_audit_event_occurred_at', 'occurred_at'),
        Index('ix_audit_event_name_occurred_at', 'event', 'occurred_at'),
        Index('ix_audit_event_actor_occurred_at', 'actor_id', 'occurred_at'),
        Index('ix_audit_event_subject', 'subject_type', 'subject_id'),
    )

    event: Mapped[str] = mapped_column(String(80), nullable=False)
    #: Null for anything the system did on its own behalf, or that a provisioning system did:
    #: those have a source rather than a person.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('account.id', ondelete='SET NULL'), nullable=True)
    #: Kept even when the actor row is gone, because the trail must outlive the account —
    #: which is precisely when it matters most.
    actor_label: Mapped[str | None] = mapped_column(String(320), nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)

    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    #: JSON column, justified (ENGINEERING.md §5): the fields differ per event type, and the
    #: catalog declares which are permitted for each. Metadata only — a test walks the
    #: catalog for field names that would imply content.
    data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, default=dict)

    #: Request context, when the event came from one. Enough to join the two planes together.
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    path: Mapped[str | None] = mapped_column(Text(), nullable=True)
    status: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    client_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text(), nullable=True)

    occurred_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False, index=False)

    actor: Mapped[Account | None] = relationship(lazy='raise')

    def __repr__(self) -> str:
        return f'AuditEvent(event={self.event!r}, subject={self.subject_type}:{self.subject_id})'


__all__ = ['AuditEvent']
