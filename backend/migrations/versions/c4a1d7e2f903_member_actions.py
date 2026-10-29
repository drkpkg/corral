"""member actions

Revision ID: c4a1d7e2f903
Revises: 6e3b99222b32
Create Date: 2026-10-13 07:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4a1d7e2f903'
down_revision = '6e3b99222b32'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('member_action',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('principal', sa.String(length=255), nullable=False),
    sa.Column('member', sa.String(length=63), nullable=False),
    sa.Column('action', sa.String(length=32), nullable=False),
    sa.Column('detail', sa.String(length=500), nullable=True),
    sa.Column('outcome', sa.String(length=16), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('member_action', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_member_action_member'), ['member'], unique=False)


def downgrade():
    with op.batch_alter_table('member_action', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_member_action_member'))
    op.drop_table('member_action')
