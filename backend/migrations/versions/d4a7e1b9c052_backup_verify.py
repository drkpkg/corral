"""backup verification and deletions

Revision ID: d4a7e1b9c052
Revises: c8f4a2d6e135
Create Date: 2026-12-24 01:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd4a7e1b9c052'
down_revision = 'c8f4a2d6e135'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('backup', sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('backup', sa.Column('verify_error', sa.Text(), nullable=True))
    op.create_table('backup_verification',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('stack_id', sa.String(length=36), nullable=False),
    sa.Column('backup_id', sa.String(length=36), nullable=True),
    sa.Column('revision', sa.Integer(), nullable=False),
    sa.Column('project', sa.String(length=63), nullable=False),
    sa.Column('member', sa.String(length=63), nullable=False),
    sa.Column('volumes', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('finding', sa.String(length=16), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['backup_id'], ['backup.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['stack_id'], ['stack.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_backup_verification_stack_id', 'backup_verification', ['stack_id'])
    op.create_index('ix_backup_verification_backup_id', 'backup_verification', ['backup_id'])
    op.create_index('backup_verification_one_copy', 'backup_verification', ['stack_id'],
                    unique=True, postgresql_where=sa.text('removed_at IS NULL'))
    op.create_table('stack_deletion',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('stack_id', sa.String(length=36), nullable=False),
    sa.Column('backup_id', sa.String(length=36), nullable=True),
    sa.Column('asked', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('status_before', sa.String(length=16), nullable=False),
    sa.Column('destroying', sa.Boolean(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['backup_id'], ['backup.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['id'], ['plan.id'], ),
    sa.ForeignKeyConstraint(['stack_id'], ['stack.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_stack_deletion_stack_id', 'stack_deletion', ['stack_id'])
    op.create_index('ix_stack_deletion_backup_id', 'stack_deletion', ['backup_id'])
    op.add_column('operation', sa.Column('verification_id', sa.String(length=36), nullable=True))
    op.add_column('operation', sa.Column('deletion_id', sa.String(length=36), nullable=True))
    op.create_index('ix_operation_verification_id', 'operation', ['verification_id'])
    op.create_index('ix_operation_deletion_id', 'operation', ['deletion_id'])
    op.create_foreign_key('operation_verification_id_fkey', 'operation', 'backup_verification',
                          ['verification_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('operation_deletion_id_fkey', 'operation', 'stack_deletion',
                          ['deletion_id'], ['id'], ondelete='SET NULL')


def downgrade():
    # What the code before this does not know: a level, and two kinds of operation.
    op.execute("UPDATE backup SET status = 'readable' WHERE status = 'verified'")
    gone = "SELECT id FROM operation WHERE kind IN ('backup-verify', 'verify-clear')"
    op.execute(f"UPDATE backup_run SET operation_id = NULL WHERE operation_id IN ({gone})")
    op.execute(f"DELETE FROM operation_step WHERE operation_id IN ({gone})")
    op.execute("DELETE FROM operation WHERE kind IN ('backup-verify', 'verify-clear')")
    op.drop_constraint('operation_deletion_id_fkey', 'operation', type_='foreignkey')
    op.drop_constraint('operation_verification_id_fkey', 'operation', type_='foreignkey')
    op.drop_column('operation', 'deletion_id')
    op.drop_column('operation', 'verification_id')
    op.drop_table('stack_deletion')
    op.drop_table('backup_verification')
    op.drop_column('backup', 'verify_error')
    op.drop_column('backup', 'verified_at')
