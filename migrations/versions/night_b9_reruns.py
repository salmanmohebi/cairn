"""Night build lane B, item 9: reruns as evidence (redo and reproduce)

Revision ID: night_b9_reruns
Revises: night_b8_run_files
Create Date: 2026-11-24 22:20:00.000000

Adds runs.rerun_of_id (nullable, indexed) and runs.rerun_kind (redo | reproduce, nullable):
the run this run redoes or reproduces. Nothing is dropped or changed.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'night_b9_reruns'
down_revision: Union[str, Sequence[str], None] = 'night_b8_run_files'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rerun_of_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('rerun_kind', sa.String(length=16), nullable=True))
        batch_op.create_index(batch_op.f('ix_runs_rerun_of_id'), ['rerun_of_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_runs_rerun_of_id'))
        batch_op.drop_column('rerun_kind')
        batch_op.drop_column('rerun_of_id')
