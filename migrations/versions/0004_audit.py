"""audit: the queryable trail

One table for both planes — the request-level trail and the domain trail — because "who
disabled this account, and when" is one question and should be one query. The inherited
system answered it by grepping whatever log rotation had kept.

No update timestamp and no update path: a record that can be edited is not an audit record.

Revision ID: 0004_audit
Revises: 0003_scim
"""

from sqlalchemy.dialects import postgresql
import sqlalchemy as sa
from alembic import op

revision = '0004_audit'
down_revision = '0003_scim'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('audit_event',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('event', sa.String(length=80), nullable=False),
    sa.Column('actor_id', sa.Uuid(), nullable=True),
    sa.Column('actor_label', sa.String(length=320), nullable=True),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('subject_type', sa.String(length=32), nullable=False),
    sa.Column('subject_id', sa.String(length=64), nullable=True),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('method', sa.String(length=10), nullable=True),
    sa.Column('path', sa.Text(), nullable=True),
    sa.Column('status', sa.Integer(), nullable=True),
    sa.Column('client_address', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.Text(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['actor_id'], ['account.id'], name=op.f('fk_audit_event_actor_id_account'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_event'))
    )
    op.create_index('ix_audit_event_actor_occurred_at', 'audit_event', ['actor_id', 'occurred_at'], unique=False)
    op.create_index('ix_audit_event_name_occurred_at', 'audit_event', ['event', 'occurred_at'], unique=False)
    op.create_index('ix_audit_event_occurred_at', 'audit_event', ['occurred_at'], unique=False)
    op.create_index('ix_audit_event_subject', 'audit_event', ['subject_type', 'subject_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_audit_event_subject', table_name='audit_event')
    op.drop_index('ix_audit_event_occurred_at', table_name='audit_event')
    op.drop_index('ix_audit_event_name_occurred_at', table_name='audit_event')
    op.drop_index('ix_audit_event_actor_occurred_at', table_name='audit_event')
    op.drop_table('audit_event')
