"""Lane 1 experiments: runs you can rerun and trust, data versions pinned at use

Revision ID: pro_lane1_experiments
Revises: 0012
Create Date: 2026-11-24 15:00:00.000000

Adds to runs:
- patch: the uncommitted `git diff HEAD` that `cairn run` saw (max 1 MB, secrets removed)
- output_tail: the last lines of the command's output (secrets removed)
- end_reason: why a run ended early, e.g. "killed (time limit or preempted)"
- data_used: the version / checksum / mtime of each dataset or data file the run used (JSON)
- heartbeat_at: the last sign of life of a running run (stays in the database)
Adds to steps:
- data_used: the same, for the data a step used
Nothing is dropped or changed; existing rows get "" / [] / NULL.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import cairn.db  # noqa: F401  (custom column types: cairn.db.UTCDateTime)


# revision identifiers, used by Alembic.
revision: str = 'pro_lane1_experiments'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('patch', sa.Text(), nullable=False, server_default=''))
        batch_op.add_column(
            sa.Column('output_tail', sa.Text(), nullable=False, server_default='')
        )
        batch_op.add_column(
            sa.Column('end_reason', sa.String(length=300), nullable=False, server_default='')
        )
        batch_op.add_column(
            sa.Column('data_used', sa.JSON(), nullable=False, server_default='[]')
        )
        batch_op.add_column(sa.Column('heartbeat_at', cairn.db.UTCDateTime(timezone=True), nullable=True))
    with op.batch_alter_table('steps', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('data_used', sa.JSON(), nullable=False, server_default='[]')
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('steps', schema=None) as batch_op:
        batch_op.drop_column('data_used')
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_column('heartbeat_at')
        batch_op.drop_column('data_used')
        batch_op.drop_column('end_reason')
        batch_op.drop_column('output_tail')
        batch_op.drop_column('patch')
