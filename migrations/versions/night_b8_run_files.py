"""Night build lane B, item 8: run files

Revision ID: night_b8_run_files
Revises: night_b3_run_source
Create Date: 2026-11-24 22:10:00.000000

Adds attachments.produced_by_run_id (nullable, indexed): the run that made the file (`cairn run
--save`, POST /runs/{id}/attachments, a signed upload URL). attachments.sha256 exists already.
Nothing is dropped or changed.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'night_b8_run_files'
down_revision: Union[str, Sequence[str], None] = 'night_b3_run_source'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('attachments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('produced_by_run_id', sa.String(length=64), nullable=True))
        batch_op.create_index(
            batch_op.f('ix_attachments_produced_by_run_id'), ['produced_by_run_id'], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('attachments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_attachments_produced_by_run_id'))
        batch_op.drop_column('produced_by_run_id')
