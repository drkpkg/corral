"""backups, and operations without a plan

Revision ID: a7d2c9e41b58
Revises: e5b8f0a3c614
Create Date: 2026-12-23 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7d2c9e41b58'
down_revision = 'e5b8f0a3c614'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('backup',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('stack_id', sa.String(length=36), nullable=False),
    sa.Column('target_id', sa.Integer(), nullable=False),
    sa.Column('revision', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('volumes', sa.JSON(), nullable=False),
    sa.Column('description', sa.String(length=64), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('readable_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('check_error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['stack_id'], ['stack.id'], ),
    sa.ForeignKeyConstraint(['target_id'], ['backup_target.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_backup_stack_id', 'backup', ['stack_id'])
    op.create_index('ix_backup_target_id', 'backup', ['target_id'])
    op.alter_column('operation', 'plan_id', existing_type=sa.String(length=36), nullable=True)
    op.add_column('operation', sa.Column('backup_id', sa.String(length=36), nullable=True))
    op.create_index('ix_operation_backup_id', 'operation', ['backup_id'])
    op.create_foreign_key('operation_backup_id_fkey', 'operation', 'backup', ['backup_id'],
                          ['id'], ondelete='SET NULL')


def downgrade():
    # An operation without a plan has no place in the older schema.
    op.execute("DELETE FROM operation_step WHERE operation_id IN "
               "(SELECT id FROM operation WHERE plan_id IS NULL)")
    op.execute("DELETE FROM operation WHERE plan_id IS NULL")
    op.drop_constraint('operation_backup_id_fkey', 'operation', type_='foreignkey')
    op.drop_index('ix_operation_backup_id', table_name='operation')
    op.drop_column('operation', 'backup_id')
    op.alter_column('operation', 'plan_id', existing_type=sa.String(length=36), nullable=False)
    op.drop_table('backup')
