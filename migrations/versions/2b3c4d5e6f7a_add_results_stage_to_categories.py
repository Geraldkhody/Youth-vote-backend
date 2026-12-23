"""add results_stage to categories, drop final_results_published

Revision ID: 2b3c4d5e6f7a
Revises: 1a2b3c4d5e6f
Create Date: 2026-12-23 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '2b3c4d5e6f7a'
down_revision = '1a2b3c4d5e6f'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('categories', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'results_stage', sa.Enum('hidden', 'public', 'final', name='results_stage'),
            nullable=False, server_default='hidden',
        ))

    with op.batch_alter_table('categories', schema=None) as batch_op:
        batch_op.alter_column('results_stage', server_default=None)

    # Carry forward whatever the old single switch already showed: if it
    # was on, every category keeps showing "final" results exactly as
    # before, so switching to per-category release changes nothing visible
    # until an admin acts again.
    conn = op.get_bind()
    was_published = conn.execute(sa.text(
        "SELECT final_results_published FROM voting_settings WHERE id = 1"
    )).scalar()
    if was_published:
        conn.execute(sa.text("UPDATE categories SET results_stage = 'final'"))

    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.drop_column('final_results_published')


def downgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'final_results_published', sa.Boolean(), nullable=False, server_default=sa.false(),
        ))

    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.alter_column('final_results_published', server_default=None)

    conn = op.get_bind()
    any_final = conn.execute(sa.text(
        "SELECT COUNT(*) FROM categories WHERE results_stage = 'final'"
    )).scalar()
    if any_final:
        conn.execute(sa.text("UPDATE voting_settings SET final_results_published = 1 WHERE id = 1"))

    with op.batch_alter_table('categories', schema=None) as batch_op:
        batch_op.drop_column('results_stage')
