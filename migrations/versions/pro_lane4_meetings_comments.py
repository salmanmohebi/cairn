"""Lane 4 (pro round): meeting follow-ups and answers in comment threads

Revision ID: pro_lane4
Revises: pro_lane3
Create Date: 2026-11-24 12:00:00.000000

Adds (nothing is dropped or changed; existing rows get NULL / false):
- meetings.follow_up_of_id: the meeting this one follows up (FK meetings.id, SET NULL), indexed
- comments.is_answer: this reply answers the question of its comment thread
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'pro_lane4'
down_revision: Union[str, Sequence[str], None] = 'pro_lane3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('meetings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('follow_up_of_id', sa.String(), nullable=True))
        batch_op.create_index(
            batch_op.f('ix_meetings_follow_up_of_id'), ['follow_up_of_id'], unique=False
        )
        batch_op.create_foreign_key(
            'fk_meetings_follow_up_of_id_meetings',
            'meetings',
            ['follow_up_of_id'],
            ['id'],
            ondelete='SET NULL',
        )
    with op.batch_alter_table('comments', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('is_answer', sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('comments', schema=None) as batch_op:
        batch_op.drop_column('is_answer')
    with op.batch_alter_table('meetings', schema=None) as batch_op:
        batch_op.drop_constraint('fk_meetings_follow_up_of_id_meetings', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_meetings_follow_up_of_id'))
        batch_op.drop_column('follow_up_of_id')
