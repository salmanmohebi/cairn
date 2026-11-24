"""Lane 3 (pro round): an Inbox you can empty, personal e-mail, first-week list

Revision ID: pro_lane3
Revises: pro_lane2_trust
Create Date: 2026-11-24 12:00:00.000000

Adds (nothing is dropped or changed; existing rows get NULL):
- notifications.done_at, snooze_until, saved_at, emailed_at (M7 Done / Snooze / Save, M6 e-mail)
- notify_prefs: one row per person, "E-mail me: off | daily | now" (M6)
- member_progress: a new member's first-week list (P1), {key: ISO time}
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import cairn.db


# revision identifiers, used by Alembic.
revision: str = 'pro_lane3'
down_revision: Union[str, Sequence[str], None] = 'pro_lane2_trust'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.add_column(sa.Column('done_at', cairn.db.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('snooze_until', cairn.db.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('saved_at', cairn.db.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('emailed_at', cairn.db.UTCDateTime(timezone=True), nullable=True))

    op.create_table('notify_prefs',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('email', sa.String(length=10), nullable=True),
    sa.Column('last_digest_at', cairn.db.UTCDateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('created_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.Column('updated_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('notify_prefs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_notify_prefs_user_id'), ['user_id'], unique=True)

    op.create_table('member_progress',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('project_id', sa.String(), nullable=False),
    sa.Column('done', sa.JSON(), nullable=False),
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('created_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.Column('updated_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'project_id')
    )
    with op.batch_alter_table('member_progress', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_member_progress_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_member_progress_user_id'), ['user_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('member_progress', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_member_progress_user_id'))
        batch_op.drop_index(batch_op.f('ix_member_progress_project_id'))
    op.drop_table('member_progress')
    with op.batch_alter_table('notify_prefs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_notify_prefs_user_id'))
    op.drop_table('notify_prefs')
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.drop_column('emailed_at')
        batch_op.drop_column('saved_at')
        batch_op.drop_column('snooze_until')
        batch_op.drop_column('done_at')
