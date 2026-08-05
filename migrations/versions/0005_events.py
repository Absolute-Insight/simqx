"""events: webhook endpoints, their filters, and who each one is about

Normalised rather than JSON lists on the endpoint row. "Which endpoints subscribe to
`account.created`" and "which endpoints concern this group" are both asked on every published
event, and a JSON list answers them by loading every row and filtering in Python. Rows also
give the audience real foreign keys, so deleting a group cannot leave an endpoint targeting a
group that no longer exists.

Revision ID: 0005_events
Revises: 0004_audit
"""

import sqlalchemy as sa
from alembic import op

revision = '0005_events'
down_revision = '0004_audit'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'event_webhook',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('label', sa.String(length=120), nullable=False),
        sa.Column('url', sa.Text(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_event_webhook')),
    )
    op.create_table(
        'event_webhook_filter',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('webhook_id', sa.Uuid(), nullable=False),
        sa.Column('pattern', sa.String(length=80), nullable=False),
        sa.ForeignKeyConstraint(
            ['webhook_id'],
            ['event_webhook.id'],
            name=op.f('fk_event_webhook_filter_webhook_id_event_webhook'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_event_webhook_filter')),
        sa.UniqueConstraint('webhook_id', 'pattern', name='uq_event_webhook_filter_webhook_id_pattern'),
    )
    op.create_index('ix_event_webhook_filter_pattern', 'event_webhook_filter', ['pattern'], unique=False)
    op.create_table(
        'event_webhook_account',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('webhook_id', sa.Uuid(), nullable=False),
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ['webhook_id'],
            ['event_webhook.id'],
            name=op.f('fk_event_webhook_account_webhook_id_event_webhook'),
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['account_id'],
            ['account.id'],
            name=op.f('fk_event_webhook_account_account_id_account'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_event_webhook_account')),
        sa.UniqueConstraint('webhook_id', 'account_id', name='uq_event_webhook_account_webhook_id_account_id'),
    )
    op.create_table(
        'event_webhook_group',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('webhook_id', sa.Uuid(), nullable=False),
        sa.Column('group_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ['webhook_id'],
            ['event_webhook.id'],
            name=op.f('fk_event_webhook_group_webhook_id_event_webhook'),
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['group_id'],
            ['group.id'],
            name=op.f('fk_event_webhook_group_group_id_group'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_event_webhook_group')),
        sa.UniqueConstraint('webhook_id', 'group_id', name='uq_event_webhook_group_webhook_id_group_id'),
    )


def downgrade() -> None:
    op.drop_table('event_webhook_group')
    op.drop_table('event_webhook_account')
    op.drop_index('ix_event_webhook_filter_pattern', table_name='event_webhook_filter')
    op.drop_table('event_webhook_filter')
    op.drop_table('event_webhook')
