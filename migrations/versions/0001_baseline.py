"""baseline: configuration table

The first migration. It creates the one table the core runtime itself owns —
configuration — because everything else belongs to a platform service or a domain
and arrives with it.

Revision ID: 0001_baseline
Revises: None
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001_baseline'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'config_entry',
        sa.Column('key', sa.String(length=200), nullable=False),
        sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('key', name=op.f('pk_config_entry')),
    )


def downgrade() -> None:
    op.drop_table('config_entry')
