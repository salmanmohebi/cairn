"""v2 module S (vault): schema changes of module S only

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-18 22:00:00

Owned by module S. Foundation created this empty slot so v2 modules never edit a shared
migration. If module S changes columns of ITS OWN tables (models/<its file>.py), it writes the
ops here by hand (op.batch_alter_table(...) for SQLite), and only for its own tables.
Tip: `uv run alembic revision --autogenerate` into a scratch file shows the needed ops; copy
only your module's ops here and delete the scratch file. tests/test_migrations.py checks that
models and migrations match.
"""
from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
