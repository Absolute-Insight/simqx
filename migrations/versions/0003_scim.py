"""scim: the external identifier a provisioning system names an account by

Unique, because two accounts claiming one external identity would make every later sync
ambiguous — and a provisioning system resolves by that identifier before it resolves by
anything else.

Revision ID: 0003_scim
Revises: 0002_identity
"""

import sqlalchemy as sa
from alembic import op

revision = '0003_scim'
down_revision = '0002_identity'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('account', sa.Column('scim_external_id', sa.String(length=255), nullable=True))
    op.create_unique_constraint('uq_account_scim_external_id', 'account', ['scim_external_id'])


def downgrade() -> None:
    op.drop_constraint('uq_account_scim_external_id', 'account', type_='unique')
    op.drop_column('account', 'scim_external_id')
