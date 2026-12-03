"""add rankings_show_counts to voting_settings

Revision ID: b1c2d3e4f5a6
Revises: a9b0c1d2e3f4
Create Date: 2026-12-01 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b1c2d3e4f5a6'
down_revision = 'a9b0c1d2e3f4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rankings_show_counts', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.drop_column('rankings_show_counts')
