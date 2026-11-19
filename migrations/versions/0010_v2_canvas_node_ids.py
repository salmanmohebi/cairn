"""v2 round 2: notes.node_id keeps the Obsidian Canvas node id of a note made by hand

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-19 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import cairn.db  # noqa: F401  (custom column types, e.g. cairn.db.UTCDateTime)


# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: Union[str, Sequence[str], None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("notes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("node_id", sa.String(length=64), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("notes", schema=None) as batch_op:
        batch_op.drop_column("node_id")
