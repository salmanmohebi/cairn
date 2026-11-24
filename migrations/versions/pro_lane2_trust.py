"""Lane 2 trust: result outcome and pinned checks

Revision ID: pro_lane2_trust
Revises: pro_lane1_experiments
Create Date: 2026-11-24 14:00:00.000000

Adds to findings (results):
- outcome (positive / negative / inconclusive, default positive)
- checked_sha, checked_evidence_sha, checked_commit: the version a check approved
- check_items: the tick boxes the checker ticked (JSON list)
Nothing is dropped or changed; existing rows get outcome "positive" and NULL pins.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'pro_lane2_trust'
down_revision: Union[str, Sequence[str], None] = 'pro_lane1_experiments'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('findings', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('outcome', sa.String(length=16), nullable=False, server_default='positive')
        )
        batch_op.add_column(sa.Column('checked_sha', sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column('checked_evidence_sha', sa.String(length=64), nullable=True)
        )
        batch_op.add_column(sa.Column('checked_commit', sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column('check_items', sa.JSON(), nullable=False, server_default='[]')
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('findings', schema=None) as batch_op:
        batch_op.drop_column('check_items')
        batch_op.drop_column('checked_commit')
        batch_op.drop_column('checked_evidence_sha')
        batch_op.drop_column('checked_sha')
        batch_op.drop_column('outcome')
