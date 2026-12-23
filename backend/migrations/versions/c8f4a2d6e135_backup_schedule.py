"""backup schedule

Revision ID: c8f4a2d6e135
Revises: b3e9f1c6d2a7
Create Date: 2026-12-23 23:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c8f4a2d6e135'
down_revision = 'b3e9f1c6d2a7'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('backup', sa.Column('scheduled_for', sa.DateTime(timezone=True), nullable=True))
    op.add_column('stack_secret', sa.Column('replaced_encrypted', sa.Text(), nullable=True))
    op.create_table('backup_run',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('stack_id', sa.String(length=36), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('refused', sa.Boolean(), nullable=False),
    sa.Column('tried_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('operation_id', sa.Integer(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['operation_id'], ['operation.id'], ),
    sa.ForeignKeyConstraint(['stack_id'], ['stack.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('stack_id', 'kind', 'due_at', name='backup_run_due_once')
    )
    op.create_index('backup_run_one_waiting', 'backup_run', ['stack_id', 'kind'], unique=True,
                    postgresql_where=sa.text("status = 'waiting'"))
    op.create_index('ix_backup_run_operation_id', 'backup_run', ['operation_id'])


def downgrade():
    op.drop_table('backup_run')
    # Before this, a backup being deleted is one whose end is not known.
    op.execute("UPDATE backup SET status = 'unknown' WHERE status = 'deleting'")
    op.drop_column('backup', 'scheduled_for')
    op.drop_column('stack_secret', 'replaced_encrypted')
