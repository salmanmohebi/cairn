"""E-mail (CAIRN_SMTP_*): password reset, invites, and your own Inbox by e-mail (pro round M6).

Personal e-mail, not a project digest (principle 6). Account settings show one choice,
"E-mail me": Off / Daily / Right away, and only when SMTP is configured.

- Only your own unread Inbox items in "Needs you" are sent: mentions, assignments, check
  requests, replies and failed runs (reasons in NEEDS_YOU_REASONS). Items that you read, marked
  Done or snoozed in the app are skipped (Linear's rule), and an item is never sent twice
  (`notifications.emailed_at`).
- Right away: an item waits SEND_DELAY first (you may read it in the app), and e-mails wait for
  work hours (WORK_HOURS in your time zone: the time zone of your first project, else UTC).
- Daily: one e-mail a day, after DIGEST_HOUR, with what is still unread.
- Default: Daily for members, Off for people who are only guests.

`send_due()` does one round (the app's background loop calls it every minute when
CAIRN_BACKGROUND_JOBS is on; `python -m cairn.mail send-due` does one round from cron).
The network call happens outside any database transaction.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import smtplib
import sys
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from email.message import EmailMessage
from typing import Any

from cairn.config import Settings, get_settings

log = logging.getLogger("cairn.mail")

EMAIL_MODES = ("off", "daily", "now")
NEEDS_YOU_REASONS = ("mention", "assigned", "review_requested", "reply", "run")
SEND_DELAY = timedelta(minutes=5)
WORK_HOURS = (8, 19)  # [start, end) in the person's time zone
DIGEST_HOUR = 8
DIGEST_MAX_AGE = timedelta(days=3)  # a daily e-mail never brings up older items
MAX_ITEMS = 20
LOOP_SECONDS = 60.0

REASON_WORDS = {
    "mention": "Mentioned you",
    "assigned": "Assigned to you",
    "review_requested": "Asks you to check",
    "reply": "Replied",
    "run": "Run failed",
}


def send_email(to: str, subject: str, text: str, settings: Settings | None = None) -> None:
    """Send one plain-text e-mail with the CAIRN_SMTP_* settings."""
    s = settings or get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from or s.smtp_user or "cairn@localhost"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
        if s.smtp_tls:
            smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


# --------------------------------------------------------------------------- preferences


def default_mode(db: Any, user_id: str) -> str:
    """Daily for members, Off for people who are only guests (or in no project)."""
    from sqlalchemy import select

    from cairn.models.core import Membership

    roles = set(db.scalars(select(Membership.role).where(Membership.user_id == user_id)))
    return "daily" if roles - {"guest"} else "off"


def email_mode(db: Any, user_id: str) -> tuple[str, bool]:
    """(mode, is_default) of one person."""
    from sqlalchemy import select

    from cairn.models.core import NotifyPrefs

    row = db.scalar(select(NotifyPrefs).where(NotifyPrefs.user_id == user_id))
    if row is not None and row.email in EMAIL_MODES:
        return row.email, False
    return default_mode(db, user_id), True


def set_email_mode(db: Any, user_id: str, mode: str) -> None:
    """Remember the choice (no commit)."""
    from sqlalchemy import select

    from cairn.models.core import NotifyPrefs

    if mode not in EMAIL_MODES:
        raise ValueError(f"Use one of: {', '.join(EMAIL_MODES)}")
    row = db.scalar(select(NotifyPrefs).where(NotifyPrefs.user_id == user_id))
    if row is None:
        db.add(NotifyPrefs(user_id=user_id, email=mode))
    else:
        row.email = mode
    db.flush()


def user_tz(db: Any, user_id: str) -> tzinfo:
    """The time zone of the person's first project (`timezone` in its settings), else UTC."""
    from sqlalchemy import select

    from cairn.models.core import Membership, Project
    from cairn.vault.fmt import get_tz

    settings = db.scalar(
        select(Project.settings)
        .join(Membership, Membership.project_id == Project.id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at)
        .limit(1)
    )
    return get_tz((settings or {}).get("timezone") if isinstance(settings, dict) else None)


# --------------------------------------------------------------------------- one round


@dataclass
class Mail:
    user_id: str
    to: str
    subject: str
    text: str
    notification_ids: list[str]
    digest: bool


def _eligible(db: Any, user_id: str, now: datetime, oldest: datetime) -> list[Any]:
    from sqlalchemy import or_, select

    from cairn.models.core import Notification
    from cairn.permissions import visible_to

    return list(
        db.scalars(
            select(Notification)
            .where(
                Notification.user_id == user_id,
                Notification.read_at.is_(None),
                Notification.done_at.is_(None),
                Notification.emailed_at.is_(None),
                or_(Notification.snooze_until.is_(None), Notification.snooze_until <= now),
                Notification.reason.in_(NEEDS_YOU_REASONS),
                Notification.created_at >= oldest,
                visible_to(Notification.project_id, user_id),
            )
            .order_by(Notification.created_at)
            .limit(MAX_ITEMS + 1)
        )
    )


def _render(db: Any, user: Any, items: list[Any], mode: str) -> tuple[str, str]:
    from cairn import entities
    from cairn.config import public_base_url
    from cairn.models.core import Project

    base = public_base_url().rstrip("/")
    projects: dict[str, Any] = {}
    lines: list[str] = []
    for n in items[:MAX_ITEMS]:
        p = projects.get(n.project_id) or db.get(Project, n.project_id)
        projects[n.project_id] = p
        ev = n.event
        info = (
            entities.resolve(db, p, ev.entity_type, ev.entity_id)
            if p is not None and ev.entity_type in entities.REGISTRY
            else None
        )
        url = f"{base}{info.url if info else f'/p/{p.slug if p else ""}'}"
        who = ev.actor or {}
        name = (who.get("agent") or {}).get("name") or (who.get("user") or {}).get("name") or ""
        if (who.get("agent") or {}).get("name") and (who.get("user") or {}).get("name"):
            name = f"{who['agent']['name']} (for {who['user']['name']})"
        head = REASON_WORDS.get(n.reason, n.reason)
        lines.append(f"- {head}: {ev.summary}")
        lines.append(f"  {name + ' · ' if name else ''}{p.name if p else ''}")
        lines.append(f"  {url}")
    more = len(items) - MAX_ITEMS
    if more > 0:
        lines.append(f"- … and {more} more in your Inbox")
    count = len(items)
    if mode == "now" and count == 1:
        subject = f"Cairn: {items[0].event.summary}"[:150]
    else:
        subject = f"Cairn: {count} {'item needs' if count == 1 else 'items need'} you"
    setting = "Right away" if mode == "now" else "Daily"
    text = (
        f"Hello {user.name},\n\n"
        + (
            "This is new in Cairn and still unread:\n\n"
            if mode == "now"
            else "Still unread in Cairn:\n\n"
        )
        + "\n".join(lines)
        + f"\n\nYour Inbox: {base}/inbox\n\n"
        f'You get this because "E-mail me" is set to {setting}. '
        f"Change it in your account settings: {base}/settings\n"
    )
    return subject, text


def collect(db: Any, now: datetime) -> list[Mail]:
    """The e-mails to send now (read only)."""
    from sqlalchemy import or_, select

    from cairn.models.core import Notification, NotifyPrefs, User

    candidates = list(
        db.scalars(
            select(Notification.user_id)
            .where(
                Notification.read_at.is_(None),
                Notification.done_at.is_(None),
                Notification.emailed_at.is_(None),
                or_(Notification.snooze_until.is_(None), Notification.snooze_until <= now),
                Notification.reason.in_(NEEDS_YOU_REASONS),
                Notification.created_at >= now - DIGEST_MAX_AGE,
            )
            .distinct()
        )
    )
    out: list[Mail] = []
    for uid in candidates:
        user = db.get(User, uid)
        if user is None or user.disabled_at is not None or not user.email:
            continue
        mode, _default = email_mode(db, uid)
        if mode == "off":
            continue
        local = now.astimezone(user_tz(db, uid))
        if mode == "now":
            if not (WORK_HOURS[0] <= local.hour < WORK_HOURS[1]):
                continue  # work can wait: held until the morning
            items = [
                n
                for n in _eligible(db, uid, now, now - DIGEST_MAX_AGE)
                if n.created_at <= now - SEND_DELAY
            ]
        else:
            if local.hour < DIGEST_HOUR:
                continue
            prefs = db.scalar(select(NotifyPrefs).where(NotifyPrefs.user_id == uid))
            last = prefs.last_digest_at if prefs is not None else None
            if last is not None and last.astimezone(local.tzinfo).date() >= local.date():
                continue  # one a day
            items = _eligible(db, uid, now, now - DIGEST_MAX_AGE)
        if not items:
            continue
        subject, text = _render(db, user, items, mode)
        out.append(
            Mail(
                user_id=uid,
                to=user.email,
                subject=subject,
                text=text,
                notification_ids=[n.id for n in items[:MAX_ITEMS]],
                digest=mode == "daily",
            )
        )
    return out


def send_due(
    now: datetime | None = None,
    send: Callable[[str, str, str], None] | None = None,
    settings: Settings | None = None,
) -> int:
    """One round: find what is due, send it, and remember what was sent. Returns the count."""
    from sqlalchemy import select, update

    from cairn.db import session_scope, utcnow
    from cairn.models.core import Notification, NotifyPrefs

    s = settings or get_settings()
    if not s.smtp_enabled and send is None:
        return 0
    now = now or utcnow()
    with session_scope() as db:
        mails = collect(db, now)
    sent = 0
    for mail in mails:
        try:
            (send or (lambda to, subj, text: send_email(to, subj, text, s)))(
                mail.to, mail.subject, mail.text
            )
        except Exception:  # noqa: BLE001 - one bad address must not stop the others
            log.warning("mail: could not send to user %s", mail.user_id, exc_info=True)
            continue
        with session_scope(write=True) as db:
            db.execute(
                update(Notification)
                .where(Notification.id.in_(mail.notification_ids))
                .values(emailed_at=now)
            )
            if mail.digest:
                row = db.scalar(select(NotifyPrefs).where(NotifyPrefs.user_id == mail.user_id))
                if row is None:
                    db.add(NotifyPrefs(user_id=mail.user_id, email=None, last_digest_at=now))
                else:
                    row.last_digest_at = now
        sent += 1
    return sent


@contextlib.asynccontextmanager
async def scheduler(settings: Settings) -> AsyncIterator[None]:
    """App lifespan: send due e-mails every minute (with background jobs and SMTP only)."""
    from starlette.concurrency import run_in_threadpool

    task: asyncio.Task[None] | None = None
    if settings.background_jobs and settings.smtp_enabled:

        async def loop() -> None:
            while True:
                await asyncio.sleep(LOOP_SECONDS)
                try:
                    await run_in_threadpool(lambda: send_due(settings=settings))
                except Exception:  # noqa: BLE001
                    log.exception("mail: a round failed")

        task = asyncio.create_task(loop(), name="cairn-mail")
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


def main(argv: list[str] | None = None) -> int:
    """`python -m cairn.mail send-due`: one round (for a cron job when background jobs are off)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args != ["send-due"]:
        print("Usage: python -m cairn.mail send-due")
        return 2
    from cairn.app import init_database

    settings = get_settings()
    init_database(settings)
    if not settings.smtp_enabled:
        print("SMTP is not configured (CAIRN_SMTP_HOST): nothing to send.")
        return 0
    print(f"Sent {send_due(settings=settings)} e-mail(s).")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
