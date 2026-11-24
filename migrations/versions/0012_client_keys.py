"""client_key on datasets, meetings, pointers and threads (REST and MCP retries make no duplicate)

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-24 09:00:00.000000

Adds a nullable column client_key and the unique index uq_<table>_client_key on
(project_id, created_by_agent_id, client_key) to datasets, meetings, pointers and threads.
Nothing is dropped or changed; existing rows get NULL.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("datasets", "meetings", "pointers", "threads")


def upgrade() -> None:
    """Upgrade schema."""
    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
            batch_op.create_index(
                f'uq_{table}_client_key',
                ['project_id', 'created_by_agent_id', 'client_key'],
                unique=True,
            )


def downgrade() -> None:
    """Downgrade schema."""
    for table in reversed(TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_index(f'uq_{table}_client_key')
            batch_op.drop_column('client_key')
