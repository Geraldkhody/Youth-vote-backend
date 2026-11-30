"""add response_note to hubtel_logs

Revision ID: d2e3f4a5b6c7
Revises: c1d2e3f4a5b6
Create Date: 2026-11-30 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd2e3f4a5b6c7'
down_revision = 'c1d2e3f4a5b6'
branch_labels = None
depends_on = None


def upgrade():
    # hubtel_logs was created with mysql_collate='utf8mb4_unicode_ci' at
    # the table level (see a1b2c3d4e5f6_add_hubtel_logs_table.py), so
    # this new column inherits it -- no per-column collation needed.
    with op.batch_alter_table('hubtel_logs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('response_note', sa.String(length=120), nullable=True))


def downgrade():
    with op.batch_alter_table('hubtel_logs', schema=None) as batch_op:
        batch_op.drop_column('response_note')
