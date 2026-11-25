"""Night build lane B, item 3: where a run record came from

Revision ID: night_b3_run_source
Revises: conn_A_stance
Create Date: 2026-11-24 22:00:00.000000

Adds runs.source (web | cli | mcp | import | sync; '' = not known). A run sent later from the
CLI outbox has source "sync": it keeps its real start and end times, and it is never "Lost?".
Nothing is dropped or changed.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'night_b3_run_source'
down_revision: Union[str, Sequence[str], None] = 'conn_A_stance'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('source', sa.String(length=16), server_default=sa.text("''"), nullable=False)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_column('source')
