"""Webhook endpoints an administrator has configured, and who each one is about.

Normalised rather than a document (§5). Filters and audience could both be JSON lists on the
endpoint row, and the inherited system kept them that way — but "which endpoints subscribe to
`account.created`" and "which endpoints concern this group" are both questions the delivery
path asks on every event, and a JSON list answers them by loading every row and filtering in
Python. Rows also give the audience real foreign keys, so deleting a group cannot leave an
endpoint targeting a group that no longer exists.
"""

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from simqx.core.db import Base, TimestampMixin, UuidPrimaryKeyMixin
from simqx.platform.identity.models import Account, Group


class EventWebhook(TimestampMixin, UuidPrimaryKeyMixin, Base):
    """One endpoint to post events to."""

    __tablename__ = 'event_webhook'

    #: What an administrator calls it in the list. Not an identifier.
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(Text(), nullable=False)
    #: Disabled endpoints keep their configuration. An endpoint that has to be deleted to be
    #: silenced gets deleted, and its filters are then somebody's afternoon to rebuild.
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)

    filters: Mapped[list[EventWebhookFilter]] = relationship(
        back_populates='webhook',
        cascade='all, delete-orphan',
        lazy='selectin',
    )
    accounts: Mapped[list[EventWebhookAccount]] = relationship(
        back_populates='webhook',
        cascade='all, delete-orphan',
        lazy='selectin',
    )
    groups: Mapped[list[EventWebhookGroup]] = relationship(
        back_populates='webhook',
        cascade='all, delete-orphan',
        lazy='selectin',
    )

    @property
    def patterns(self) -> tuple[str, ...]:
        return tuple(entry.pattern for entry in self.filters)

    @property
    def is_targeted(self) -> bool:
        """Whether this endpoint asked for events about particular people.

        An untargeted endpoint gets everything its filters select. A targeted one is the
        narrower case, and an event that concerns nobody reaches only untargeted endpoints —
        otherwise "tell me about these users" quietly becomes "tell me about the deployment".
        """
        return bool(self.accounts or self.groups)


class EventWebhookFilter(UuidPrimaryKeyMixin, Base):
    """One event pattern this endpoint subscribes to."""

    __tablename__ = 'event_webhook_filter'
    __table_args__ = (
        UniqueConstraint('webhook_id', 'pattern', name='uq_event_webhook_filter_webhook_id_pattern'),
        Index('ix_event_webhook_filter_pattern', 'pattern'),
    )

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('event_webhook.id', ondelete='CASCADE'),
        nullable=False,
    )
    pattern: Mapped[str] = mapped_column(String(80), nullable=False)

    webhook: Mapped[EventWebhook] = relationship(back_populates='filters')


class EventWebhookAccount(UuidPrimaryKeyMixin, Base):
    """This endpoint is about this account."""

    __tablename__ = 'event_webhook_account'
    __table_args__ = (
        UniqueConstraint('webhook_id', 'account_id', name='uq_event_webhook_account_webhook_id_account_id'),
    )

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('event_webhook.id', ondelete='CASCADE'),
        nullable=False,
    )
    #: Cascades: a deleted account takes its targeting with it, rather than leaving an
    #: endpoint pointed at an identifier nobody can resolve.
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('account.id', ondelete='CASCADE'),
        nullable=False,
    )

    webhook: Mapped[EventWebhook] = relationship(back_populates='accounts')
    account: Mapped[Account] = relationship()


class EventWebhookGroup(UuidPrimaryKeyMixin, Base):
    """This endpoint is about the members of this group."""

    __tablename__ = 'event_webhook_group'
    __table_args__ = (UniqueConstraint('webhook_id', 'group_id', name='uq_event_webhook_group_webhook_id_group_id'),)

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('event_webhook.id', ondelete='CASCADE'),
        nullable=False,
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('group.id', ondelete='CASCADE'),
        nullable=False,
    )

    webhook: Mapped[EventWebhook] = relationship(back_populates='groups')
    group: Mapped[Group] = relationship()


__all__ = ['EventWebhook', 'EventWebhookAccount', 'EventWebhookFilter', 'EventWebhookGroup']
