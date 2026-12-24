"""backup targets and the recovery key

Revision ID: e5b8f0a3c614
Revises: c4a1d7e2f903
Create Date: 2026-12-23 08:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b8f0a3c614'
down_revision = 'c4a1d7e2f903'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('backup_target',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=30), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('prefix', sa.String(length=200), nullable=False),
    sa.Column('encrypted', sa.Boolean(), nullable=False),
    sa.Column('settings_encrypted', sa.Text(), nullable=False),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('check_error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('backup_recovery_key',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('singleton', sa.Boolean(), nullable=False),
    sa.Column('key_encrypted', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('downloaded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('downloaded_by', sa.String(length=255), nullable=True),
    sa.CheckConstraint('singleton', name='backup_recovery_key_is_singleton'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('singleton')
    )


def downgrade():
    op.drop_table('backup_recovery_key')
    op.drop_table('backup_target')
