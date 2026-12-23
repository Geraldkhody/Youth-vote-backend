"""add committee scoring

Revision ID: 1a2b3c4d5e6f
Revises: d7e8f9a0b1c2
Create Date: 2026-12-22 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '1a2b3c4d5e6f'
down_revision = 'd7e8f9a0b1c2'
branch_labels = None
depends_on = None


def upgrade():
    # Widen admin_role to add "committee" -- existing rows keep their
    # current value, nothing to backfill.
    with op.batch_alter_table('admin_users', schema=None) as batch_op:
        batch_op.alter_column(
            'role',
            existing_type=sa.Enum('admin', 'viewer', name='admin_role'),
            type_=sa.Enum('admin', 'viewer', 'committee', name='admin_role'),
            existing_nullable=False,
        )

    op.create_table(
        'committee_scores',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('nominee_id', sa.Integer(), nullable=False),
        # A 0 is a real score ("I do not want to score this nominee") and
        # counts in the average -- there is no NULL/"skipped" state.
        sa.Column('score', sa.SmallInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('score >= 0 AND score <= 10', name='ck_committee_scores_score_range'),
        sa.ForeignKeyConstraint(['member_id'], ['admin_users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['nominee_id'], ['nominees.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('member_id', 'nominee_id', name='uq_committee_scores_member_nominee'),
        mysql_charset='utf8mb4', mysql_collate='utf8mb4_unicode_ci',
    )
    with op.batch_alter_table('committee_scores', schema=None) as batch_op:
        batch_op.create_index('ix_committee_scores_nominee_id', ['nominee_id'])

    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'committee_scoring_locked', sa.Boolean(), nullable=False, server_default=sa.false(),
        ))
        batch_op.add_column(sa.Column(
            'final_results_published', sa.Boolean(), nullable=False, server_default=sa.false(),
        ))

    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.alter_column('committee_scoring_locked', server_default=None)
        batch_op.alter_column('final_results_published', server_default=None)


def downgrade():
    with op.batch_alter_table('voting_settings', schema=None) as batch_op:
        batch_op.drop_column('final_results_published')
        batch_op.drop_column('committee_scoring_locked')

    # Drop the table outright rather than its index first -- MySQL/MariaDB
    # refuse to drop an index that a foreign key still depends on, and
    # dropping the whole table removes the index and the FK together.
    op.drop_table('committee_scores')

    with op.batch_alter_table('admin_users', schema=None) as batch_op:
        batch_op.alter_column(
            'role',
            existing_type=sa.Enum('admin', 'viewer', 'committee', name='admin_role'),
            type_=sa.Enum('admin', 'viewer', name='admin_role'),
            existing_nullable=False,
        )
