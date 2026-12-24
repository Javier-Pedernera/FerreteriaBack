"""agregar service a arca_tokens

Revision ID: c8dce6290216
Revises: d8e2f4a6b9c1
Create Date: 2026-12-23 21:09:11.747453

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c8dce6290216'
down_revision = 'd8e2f4a6b9c1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('arca_tokens', schema=None) as batch_op:
        batch_op.add_column(sa.Column('service', sa.String(length=50), server_default='wsfe', nullable=False))


def downgrade():
    with op.batch_alter_table('arca_tokens', schema=None) as batch_op:
        batch_op.drop_column('service')
