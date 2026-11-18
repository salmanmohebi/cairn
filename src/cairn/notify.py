"""Notifications fan-out (module J owns this file).

`cairn.events.record_event` calls `on_event(db, event)` right after it inserts an event, inside a
SAVEPOINT: if this function raises, its changes are rolled back and the write still succeeds.

Module J implements here:
- the @mention parser (`@name` of project members in Markdown bodies),
- the fan-out rules: assignee -> "assigned", followers of the entity or the project -> "follow",
  mentioned users -> "mention", replies -> "reply", review requests -> "review_requested".
Create rows with `cairn.models.Notification(user_id, project_id, event_id, reason)`.
Never notify the actor of the event about their own action.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from cairn.models.core import Event


def on_event(db: Session, event: Event) -> None:
    """Create Notification rows for this event. TODO(module J): implement."""
    return None
