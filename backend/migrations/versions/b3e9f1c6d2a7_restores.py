"""restores

Revision ID: b3e9f1c6d2a7
Revises: a7d2c9e41b58
Create Date: 2026-12-23 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b3e9f1c6d2a7'
down_revision = 'a7d2c9e41b58'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('backup_restore',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('stack_id', sa.String(length=36), nullable=False),
    sa.Column('backup_id', sa.String(length=36), nullable=True),
    sa.Column('plan_id', sa.String(length=36), nullable=False),
    sa.Column('revision', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('status_before', sa.String(length=16), nullable=False),
    sa.Column('status_at_apply', sa.String(length=16), nullable=False),
    sa.Column('volumes', sa.JSON(), nullable=False),
    sa.Column('secrets', sa.JSON(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['backup_id'], ['backup.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['plan_id'], ['plan.id'], ),
    sa.ForeignKeyConstraint(['stack_id'], ['stack.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_backup_restore_stack_id', 'backup_restore', ['stack_id'])
    op.add_column('operation', sa.Column('restore_id', sa.String(length=36), nullable=True))
    op.create_index('ix_operation_restore_id', 'operation', ['restore_id'])
    op.create_foreign_key('operation_restore_id_fkey', 'operation', 'backup_restore',
                          ['restore_id'], ['id'])


def downgrade():
    # The second operation of a restore has neither a plan nor a backup to say what it was.
    op.execute("DELETE FROM operation_step WHERE operation_id IN "
               "(SELECT id FROM operation WHERE restore_id IS NOT NULL AND plan_id IS NULL)")
    op.execute("DELETE FROM operation WHERE restore_id IS NOT NULL AND plan_id IS NULL")
    op.drop_constraint('operation_restore_id_fkey', 'operation', type_='foreignkey')
    op.drop_index('ix_operation_restore_id', table_name='operation')
    op.drop_column('operation', 'restore_id')
    op.drop_table('backup_restore')
