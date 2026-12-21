"""rename viewer_start_votes/payments to viewer_subtract_votes/payments

Revision ID: d7e8f9a0b1c2
Revises: bef395d31b6f
Create Date: 2026-12-21 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd7e8f9a0b1c2'
down_revision = 'bef395d31b6f'
branch_labels = None
depends_on = None


def upgrade():
    # The admin now sets amounts to SUBTRACT from the real totals shown to
    # the viewer role (instead of a starting figure to add on top), so
    # these two columns are renamed to match. viewer_start_amount_pesewas,
    # viewer_after_vote_id and viewer_report_set_at are left in place,
    # unused -- the viewer summary's amount is now derived from the vote
    # count (one vote = GHS 1.00 in this view).
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.alter_column(
            'viewer_start_votes', new_column_name='viewer_subtract_votes',
            existing_type=sa.Integer(), existing_nullable=True,
        )
        batch_op.alter_column(
            'viewer_start_payments', new_column_name='viewer_subtract_payments',
            existing_type=sa.Integer(), existing_nullable=True,
        )


def downgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.alter_column(
            'viewer_subtract_payments', new_column_name='viewer_start_payments',
            existing_type=sa.Integer(), existing_nullable=True,
        )
        batch_op.alter_column(
            'viewer_subtract_votes', new_column_name='viewer_start_votes',
            existing_type=sa.Integer(), existing_nullable=True,
        )
