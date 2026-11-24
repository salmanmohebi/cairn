"""Lane 5 (pro round): agent work sessions (D6)

Revision ID: pro_lane5
Revises: pro_lane4
Create Date: 2026-11-24 14:00:00.000000

Adds the table agent_sessions: an index of the events whose payload names a session (what one
agent did in one sitting: started, last event, wrap-up note, review). Nothing is dropped or
changed. The events stay the truth; cairn.agent_sessions.reindex() builds the table again.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import cairn.db


# revision identifiers, used by Alembic.
revision: str = 'pro_lane5'
down_revision: Union[str, Sequence[str], None] = 'pro_lane4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'agent_sessions',
        sa.Column('project_id', sa.String(), nullable=False),
        sa.Column('agent_id', sa.String(), nullable=True),
        sa.Column('user_id', sa.String(), nullable=True),
        sa.Column('source', sa.String(length=8), nullable=False),
        sa.Column('client_key', sa.String(length=100), nullable=True),
        sa.Column('started_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column('last_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column('n_events', sa.Integer(), nullable=False),
        sa.Column('last_summary', sa.Text(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('note_at', cairn.db.UTCDateTime(timezone=True), nullable=True),
        sa.Column('reviewed_at', cairn.db.UTCDateTime(timezone=True), nullable=True),
        sa.Column('reviewed_by_user_id', sa.String(), nullable=True),
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('created_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
        sa.Column('updated_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['reviewed_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('agent_sessions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_agent_sessions_agent_id'), ['agent_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_agent_sessions_last_at'), ['last_at'], unique=False)
        batch_op.create_index(
            batch_op.f('ix_agent_sessions_project_id'), ['project_id'], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('agent_sessions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_agent_sessions_project_id'))
        batch_op.drop_index(batch_op.f('ix_agent_sessions_last_at'))
        batch_op.drop_index(batch_op.f('ix_agent_sessions_agent_id'))
    op.drop_table('agent_sessions')
