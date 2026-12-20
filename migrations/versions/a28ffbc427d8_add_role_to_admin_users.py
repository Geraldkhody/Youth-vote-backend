"""add role to admin_users

Revision ID: a28ffbc427d8
Revises: c2d3e4f5a6b7
Create Date: 2026-12-20 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a28ffbc427d8'
down_revision = 'c2d3e4f5a6b7'
branch_labels = None
depends_on = None


def upgrade():
    # server_default='admin' backfills every existing row as a full admin,
    # matching the model's default -- no existing admin loses access.
    with op.batch_alter_table('admin_users', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'role', sa.Enum('admin', 'viewer', name='admin_role'), nullable=False, server_default='admin',
        ))

    with op.batch_alter_table('admin_users', schema=None) as batch_op:
        batch_op.alter_column('role', server_default=None)


def downgrade():
    with op.batch_alter_table('admin_users', schema=None) as batch_op:
        batch_op.drop_column('role')
