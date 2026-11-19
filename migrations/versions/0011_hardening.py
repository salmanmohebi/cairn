"""Final round: hardening and new features (one migration for the whole round, PLAN L0)

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-19 05:00:00.000000

Adds:
- users.disabled_at; sessions index on expires_at
- api_tokens.project_ids (JSON, null = all projects), api_tokens.expires_at (null = never);
  the new token scope "log" needs no schema change
- agents.paused_at
- projects.agent_rules (Markdown), projects.checklist_dismissed_at
- memberships.last_seen_at ("since your last visit")
- findings.checked_by_user_id, checked_at, check_note
- steps.outcome, steps.done_on
- client_key on steps, findings, runs, issues, comments, ideas, tasks, decisions, with a unique
  index uq_<table>_client_key on (project_id, created_by_agent_id, client_key)
- runs.code, runs.environment, runs.seed, runs.compute (JSON)
- links indexes ix_links_dst_rel (dst_type, dst_id, rel) and ix_links_src_rel (src_type, src_id, rel)
- papers.citekey, unique per project (uq_papers_citekey)
- tables calendar_feeds and presentations (an index of presentations/<slug>.md)
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import cairn.db  # noqa: F401  (custom column types, e.g. cairn.db.UTCDateTime)


# revision identifiers, used by Alembic.
revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('calendar_feeds',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('project_id', sa.String(), nullable=True),
    sa.Column('secret_hash', sa.String(length=64), nullable=False),
    sa.Column('revoked_at', cairn.db.UTCDateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('created_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.Column('updated_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('calendar_feeds', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_calendar_feeds_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_calendar_feeds_secret_hash'), ['secret_hash'], unique=True)
        batch_op.create_index(batch_op.f('ix_calendar_feeds_user_id'), ['user_id'], unique=False)

    op.create_table('presentations',
    sa.Column('project_id', sa.String(), nullable=False),
    sa.Column('slug', sa.String(length=200), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('path', sa.String(length=500), nullable=False),
    sa.Column('slide_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('created_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.Column('updated_at', cairn.db.UTCDateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'slug')
    )
    with op.batch_alter_table('presentations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_presentations_project_id'), ['project_id'], unique=False)

    with op.batch_alter_table('agents', schema=None) as batch_op:
        batch_op.add_column(sa.Column('paused_at', cairn.db.UTCDateTime(timezone=True), nullable=True))

    with op.batch_alter_table('api_tokens', schema=None) as batch_op:
        batch_op.add_column(sa.Column('project_ids', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('expires_at', cairn.db.UTCDateTime(timezone=True), nullable=True))

    with op.batch_alter_table('comments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_comments_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('decisions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_decisions_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('findings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('checked_by_user_id', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('checked_at', cairn.db.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('check_note', sa.Text(), server_default=sa.text("('')"), nullable=False))
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_findings_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)
        batch_op.create_foreign_key('fk_findings_checked_by_user_id', 'users', ['checked_by_user_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('ideas', schema=None) as batch_op:
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_ideas_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('issues', schema=None) as batch_op:
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_issues_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('links', schema=None) as batch_op:
        batch_op.create_index('ix_links_dst_rel', ['dst_type', 'dst_id', 'rel'], unique=False)
        batch_op.create_index('ix_links_src_rel', ['src_type', 'src_id', 'rel'], unique=False)

    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.add_column(sa.Column('last_seen_at', cairn.db.UTCDateTime(timezone=True), nullable=True))

    with op.batch_alter_table('papers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('citekey', sa.String(length=200), nullable=True))
        batch_op.create_index('uq_papers_citekey', ['project_id', 'citekey'], unique=True)

    with op.batch_alter_table('projects', schema=None) as batch_op:
        batch_op.add_column(sa.Column('agent_rules', sa.Text(), server_default=sa.text("('')"), nullable=False))
        batch_op.add_column(sa.Column('checklist_dismissed_at', cairn.db.UTCDateTime(timezone=True), nullable=True))

    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('code', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('environment', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('seed', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('compute', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_runs_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('sessions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_sessions_expires_at'), ['expires_at'], unique=False)

    with op.batch_alter_table('steps', schema=None) as batch_op:
        batch_op.add_column(sa.Column('outcome', sa.Text(), server_default=sa.text("('')"), nullable=False))
        batch_op.add_column(sa.Column('done_on', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_steps_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('client_key', sa.String(length=100), nullable=True))
        batch_op.create_index('uq_tasks_client_key', ['project_id', 'created_by_agent_id', 'client_key'], unique=True)

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('disabled_at', cairn.db.UTCDateTime(timezone=True), nullable=True))



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('disabled_at')

    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.drop_index('uq_tasks_client_key')
        batch_op.drop_column('client_key')

    with op.batch_alter_table('steps', schema=None) as batch_op:
        batch_op.drop_index('uq_steps_client_key')
        batch_op.drop_column('client_key')
        batch_op.drop_column('done_on')
        batch_op.drop_column('outcome')

    with op.batch_alter_table('sessions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_sessions_expires_at'))

    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_index('uq_runs_client_key')
        batch_op.drop_column('client_key')
        batch_op.drop_column('compute')
        batch_op.drop_column('seed')
        batch_op.drop_column('environment')
        batch_op.drop_column('code')

    with op.batch_alter_table('projects', schema=None) as batch_op:
        batch_op.drop_column('checklist_dismissed_at')
        batch_op.drop_column('agent_rules')

    with op.batch_alter_table('papers', schema=None) as batch_op:
        batch_op.drop_index('uq_papers_citekey')
        batch_op.drop_column('citekey')

    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.drop_column('last_seen_at')

    with op.batch_alter_table('links', schema=None) as batch_op:
        batch_op.drop_index('ix_links_src_rel')
        batch_op.drop_index('ix_links_dst_rel')

    with op.batch_alter_table('issues', schema=None) as batch_op:
        batch_op.drop_index('uq_issues_client_key')
        batch_op.drop_column('client_key')

    with op.batch_alter_table('ideas', schema=None) as batch_op:
        batch_op.drop_index('uq_ideas_client_key')
        batch_op.drop_column('client_key')

    with op.batch_alter_table('findings', schema=None) as batch_op:
        # SQLite: batch mode rebuilds the table without the dropped column and its foreign key
        batch_op.drop_index('uq_findings_client_key')
        batch_op.drop_column('client_key')
        batch_op.drop_column('check_note')
        batch_op.drop_column('checked_at')
        batch_op.drop_column('checked_by_user_id')

    with op.batch_alter_table('decisions', schema=None) as batch_op:
        batch_op.drop_index('uq_decisions_client_key')
        batch_op.drop_column('client_key')

    with op.batch_alter_table('comments', schema=None) as batch_op:
        batch_op.drop_index('uq_comments_client_key')
        batch_op.drop_column('client_key')

    with op.batch_alter_table('api_tokens', schema=None) as batch_op:
        batch_op.drop_column('expires_at')
        batch_op.drop_column('project_ids')

    with op.batch_alter_table('agents', schema=None) as batch_op:
        batch_op.drop_column('paused_at')

    with op.batch_alter_table('presentations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_presentations_project_id'))

    op.drop_table('presentations')
    with op.batch_alter_table('calendar_feeds', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_calendar_feeds_user_id'))
        batch_op.drop_index(batch_op.f('ix_calendar_feeds_secret_hash'))
        batch_op.drop_index(batch_op.f('ix_calendar_feeds_project_id'))

    op.drop_table('calendar_feeds')
