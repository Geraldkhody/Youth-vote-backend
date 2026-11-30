"""add nominations_closed and nominations_closes_at to voting_settings

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-11-30 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e3f4a5b6c7d8'
down_revision = 'd2e3f4a5b6c7'
branch_labels = None
depends_on = None


def upgrade():
    # voting_settings was created with mysql_collate='utf8mb4_unicode_ci' at
    # the table level (see b2c3d4e5f6a7_add_voting_settings_table.py), so
    # these new columns inherit it -- no per-column collation needed.
    # server_default='0' backfills the existing single row with "nominations
    # stay open", matching the model's default=False.
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('nominations_closed', sa.Boolean(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('nominations_closes_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.alter_column('nominations_closed', server_default=None)


def downgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.drop_column('nominations_closes_at')
        batch_op.drop_column('nominations_closed')
