"""add viewer reporting columns to voting_settings

Revision ID: bef395d31b6f
Revises: a28ffbc427d8
Create Date: 2026-12-20 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'bef395d31b6f'
down_revision = 'a28ffbc427d8'
branch_labels = None
depends_on = None


def upgrade():
    # Additive only -- existing behaviour (admin tallies, public rankings)
    # never reads these columns. server_default='0' backfills the existing
    # single row so viewer_report_enabled starts "off", matching the
    # model's default=False.
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('viewer_report_enabled', sa.Boolean(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('viewer_start_votes', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('viewer_start_amount_pesewas', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('viewer_start_payments', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('viewer_after_vote_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('viewer_report_set_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.alter_column('viewer_report_enabled', server_default=None)


def downgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.drop_column('viewer_report_set_at')
        batch_op.drop_column('viewer_after_vote_id')
        batch_op.drop_column('viewer_start_payments')
        batch_op.drop_column('viewer_start_amount_pesewas')
        batch_op.drop_column('viewer_start_votes')
        batch_op.drop_column('viewer_report_enabled')
