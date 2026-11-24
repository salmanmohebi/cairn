"""Connections lane A: stance on evidence links

Revision ID: conn_A_stance
Revises: pro_lane5
Create Date: 2026-11-24 18:00:00.000000

Adds the nullable column links.stance (supports | opposes | informs). Null means "use the
result's outcome" (cairn.connections.effective_stance). Nothing is dropped or changed. The
link walk (cairn.links.walk) uses the existing indexes ix_links_src_rel and ix_links_dst_rel.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'conn_A_stance'
down_revision: Union[str, Sequence[str], None] = 'pro_lane5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('links', schema=None) as batch_op:
        batch_op.add_column(sa.Column('stance', sa.String(length=16), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('links', schema=None) as batch_op:
        batch_op.drop_column('stance')
