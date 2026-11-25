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

Sending (`send_email`): port 465 = TLS from the start, other ports = STARTTLS (required, unless
CAIRN_SMTP_TLS=false for a local relay). CAIRN_SMTP_FROM may be "Cairn <noreply@example.org>" or a
bare address. Every e-mail has a plain-text part, Date, Message-ID, and Reply-To =
CAIRN_ADMIN_EMAIL when set. Each SMTP step times out after SMTP_TIMEOUT; a failure is logged in
one line and raised as MailError, never with the password. Invites use `send_soon` (waits at most
INVITE_WAIT_SECONDS, the invite link is returned either way); password resets go out as a
background task. `python -m cairn.manage test-mail you@example.org` sends a test e-mail.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import smtplib
import socket
import ssl
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Any
from urllib.parse import quote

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
SMTP_TIMEOUT = 10.0  # seconds for each step with the SMTP server (connect, login, send)
INVITE_WAIT_SECONDS = 15.0  # an invite request waits at most this long for its e-mail
IMPLICIT_TLS_PORTS = {465}  # TLS from the first byte (SMTPS); other ports use STARTTLS
DEFAULT_SENDER_NAME = "Cairn"

REASON_WORDS = {
    "mention": "Mentioned you",
    "assigned": "Assigned to you",
    "review_requested": "Asks you to check",
    "reply": "Replied",
    "run": "Run failed",
}


class MailError(Exception):
    """An e-mail could not be sent. The message is safe to show and log (never the password)."""


def sender(settings: Settings | None = None) -> Address:
    """The From address: CAIRN_SMTP_FROM as "Name <addr>" or a bare address (then the name is
    "Cairn"); empty = the SMTP login, else cairn@<host>. Raises MailError when it is not valid."""
    s = settings or get_settings()
    raw = (s.smtp_from or "").strip()
    if not raw:
        user = s.smtp_user.strip()
        raw = user if "@" in user else f"cairn@{s.smtp_host.strip() or 'localhost'}"
    name, addr = parseaddr(raw)
    if "@" not in addr or addr.startswith("@") or addr.endswith("@"):
        raise MailError(
            f'CAIRN_SMTP_FROM is not a valid address: "{raw}". '
            'Use "Cairn <noreply@example.org>" or "noreply@example.org".'
        )
    try:
        return Address(display_name=name.strip() or DEFAULT_SENDER_NAME, addr_spec=addr)
    except (ValueError, IndexError, HeaderParseError) as e:
        raise MailError(f'CAIRN_SMTP_FROM is not a valid address: "{raw}" ({e})') from None


def security(settings: Settings | None = None) -> str:
    """How the connection is protected: "ssl" (port 465), "starttls" (CAIRN_SMTP_TLS, the
    default, e.g. port 587) or "none" (CAIRN_SMTP_TLS=false: only for a local mail relay)."""
    s = settings or get_settings()
    if s.smtp_port in IMPLICIT_TLS_PORTS:
        return "ssl"
    return "starttls" if s.smtp_tls else "none"


def smtp_status(settings: Settings | None = None) -> dict[str, Any]:
    """What the server knows about its e-mail setup, for a health or status page. Never the
    password (only whether one is set)."""
    s = settings or get_settings()
    out: dict[str, Any] = {"configured": s.smtp_enabled}
    if not s.smtp_enabled:
        return out
    try:
        frm: str | None = str(sender(s))
        problem = None
    except MailError as e:
        frm, problem = None, str(e)
    out.update(
        host=s.smtp_host.strip(),
        port=s.smtp_port,
        security=security(s),
        login=bool(s.smtp_user.strip()),
        password_set=bool(s.smtp_password),
        sender=frm,
        problem=problem,
    )
    return out


def build_message(
    to: str,
    subject: str,
    text: str,
    settings: Settings | None = None,
    html: str | None = None,
) -> EmailMessage:
    """One e-mail: always a plain-text part (HTML is optional), with From, To, Date, a
    Message-ID, and Reply-To = CAIRN_ADMIN_EMAIL when it is set."""
    s = settings or get_settings()
    frm = sender(s)
    msg = EmailMessage()
    msg["From"] = frm
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = make_msgid(domain=frm.domain or None)
    admin = s.admin_email.strip()
    if admin and "@" in admin:
        msg["Reply-To"] = admin
    msg["Auto-Submitted"] = "auto-generated"  # no out-of-office replies to the robot
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def _mask(address: str) -> str:
    """ada@example.org -> a…@example.org (enough to find it in the log)."""
    local, _, domain = address.partition("@")
    return f"{local[:1]}…@{domain}" if domain else "…"


def _scrub(text: str, s: Settings) -> str:
    """Remove the password (also base64 as in AUTH PLAIN/LOGIN) from a message."""
    pw = s.smtp_password
    if not pw:
        return text
    secrets = {pw, base64.b64encode(pw.encode()).decode()}
    secrets.add(base64.b64encode(f"\0{s.smtp_user}\0{pw}".encode()).decode())
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def _smtp_reply(e: smtplib.SMTPResponseException) -> str:
    msg = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else e.smtp_error
    return f"{e.smtp_code} {msg}".strip()


def explain(e: BaseException, settings: Settings | None = None) -> str:
    """A clear, one-line reason for an SMTP failure, with the server's own answer. Never the
    password."""
    s = settings or get_settings()
    where = f"{s.smtp_host}:{s.smtp_port}"
    if isinstance(e, MailError):
        out = str(e)
    elif isinstance(e, smtplib.SMTPAuthenticationError):
        out = (
            f"Login failed ({_smtp_reply(e)}). Check CAIRN_SMTP_USER and CAIRN_SMTP_PASSWORD "
            "(for Brevo: the SMTP login and an SMTP key, not your account password)."
        )
    elif isinstance(e, smtplib.SMTPSenderRefused):
        out = (
            f"The server refused the sender {e.sender} ({_smtp_reply(e)}). Use a sender "
            "address that your mail service has verified (CAIRN_SMTP_FROM)."
        )
    elif isinstance(e, smtplib.SMTPRecipientsRefused):
        parts = [
            f"{to} ({code} {m.decode(errors='replace') if isinstance(m, bytes) else m})"
            for to, (code, m) in e.recipients.items()
        ]
        out = f"The server refused the recipient: {', '.join(parts)}."
    elif isinstance(e, smtplib.SMTPNotSupportedError):
        out = (
            f"{where} does not offer STARTTLS ({e}). Use port 587 with STARTTLS or port 465 "
            "(TLS); set CAIRN_SMTP_TLS=false only for a local mail relay."
        )
    elif isinstance(e, smtplib.SMTPResponseException):
        out = f"The SMTP server answered {_smtp_reply(e)}."
    elif isinstance(e, TimeoutError) or (
        isinstance(e, smtplib.SMTPServerDisconnected) and "timed out" in str(e)
    ):
        out = f"No answer from {where} within {SMTP_TIMEOUT:g} seconds (timed out)."
    elif isinstance(e, smtplib.SMTPServerDisconnected):
        out = (
            f"{where} closed the connection ({e or 'no reason given'}). "
            "Port 465 needs TLS from the start; 587 uses STARTTLS."
        )
    elif isinstance(e, ssl.SSLError):
        out = f"TLS with {where} failed: {e}."
    elif isinstance(e, socket.gaierror):
        out = f"Unknown mail server host {s.smtp_host!r} ({e})."
    elif isinstance(e, OSError):
        out = f"Could not connect to {where}: {e}."
    else:
        out = f"{type(e).__name__}: {e}"
    return _scrub(out, s)


def _deliver(msg: EmailMessage, s: Settings, timeout: float) -> None:
    host = s.smtp_host.strip()
    helo = msg["From"].addresses[0].domain or "localhost"
    mode = security(s)
    smtp: smtplib.SMTP
    if mode == "ssl":
        smtp = smtplib.SMTP_SSL(
            host, s.smtp_port, local_hostname=helo, timeout=timeout, context=_ssl_context()
        )
    else:
        smtp = smtplib.SMTP(host, s.smtp_port, local_hostname=helo, timeout=timeout)
    with smtp:
        if mode == "starttls":  # required: never fall back to sending in clear text
            smtp.starttls(context=_ssl_context())
            smtp.ehlo()
        if s.smtp_user.strip():
            smtp.login(s.smtp_user.strip(), s.smtp_password)
        smtp.send_message(msg)


def send_email(
    to: str,
    subject: str,
    text: str,
    settings: Settings | None = None,
    *,
    html: str | None = None,
    timeout: float | None = None,
) -> None:
    """Send one e-mail with the CAIRN_SMTP_* settings: port 465 = TLS, otherwise STARTTLS
    (unless CAIRN_SMTP_TLS=false). Logs one line; raises MailError with a clear reason (never
    the password) when it fails."""
    s = settings or get_settings()
    if not s.smtp_enabled:
        raise MailError("E-mail is not set up on this server (CAIRN_SMTP_HOST is empty).")
    where = f"{s.smtp_host.strip()}:{s.smtp_port}"
    started = time.monotonic()
    try:
        msg = build_message(to, subject, text, s, html=html)
        _deliver(msg, s, SMTP_TIMEOUT if timeout is None else timeout)
    except Exception as e:  # noqa: BLE001 - every failure becomes one clear MailError
        reason = explain(e, s)
        log.warning(
            "mail: could not send %r to %s via %s: %s", subject[:60], _mask(to), where, reason
        )
        raise MailError(reason) from None
    log.info(
        "mail: sent %r to %s via %s (%.1fs)",
        subject[:60],
        _mask(to),
        where,
        time.monotonic() - started,
    )


def send_soon(
    to: str,
    subject: str,
    text: str,
    settings: Settings | None = None,
    wait: float | None = None,
) -> tuple[bool, str | None]:
    """Send in a background thread and wait at most `wait` seconds (INVITE_WAIT_SECONDS) for the
    answer, so a slow mail server never holds a request. Returns (sent, error to show)."""
    s = settings or get_settings()
    result: dict[str, str | None] = {}

    def run() -> None:
        try:
            send_email(to, subject, text, s)
            result["error"] = None
        except MailError as e:
            result["error"] = str(e)
        except Exception as e:  # noqa: BLE001
            result["error"] = explain(e, s)

    thread = threading.Thread(target=run, name="cairn-mail-send", daemon=True)
    thread.start()
    thread.join(INVITE_WAIT_SECONDS if wait is None else wait)
    if "error" not in result:
        log.warning("mail: %r to %s is still being sent after the wait", subject[:60], _mask(to))
        return False, (
            "The mail server is slow: the e-mail may still arrive. To be sure, copy the link "
            "and send it yourself."
        )
    if result["error"] is not None:
        return False, "The e-mail could not be sent. Copy the link and send it yourself."
    return True, None


# --------------------------------------------------------------------------- texts


def invite_text(inviter: str, project_name: str, role: str, url: str) -> tuple[str, str]:
    """(subject, text) of an invite e-mail. `url` is built from CAIRN_BASE_URL."""
    subject = f'{inviter} invited you to "{project_name}" on Cairn'
    text = (
        f'Hello,\n\n{inviter} invited you to join the project "{project_name}" on Cairn '
        f"as {role}.\n\nOpen this link to join (you can log in or create an account):\n{url}\n\n"
        "If you did not expect this e-mail, you can ignore it.\n"
    )
    return subject, text


def sample_text(base_url: str, settings: Settings) -> tuple[str, str]:
    """(subject, text) of `python -m cairn.manage test-mail`."""
    subject = "Cairn test e-mail"
    text = (
        "Hello,\n\nThis is a test e-mail from your Cairn server. E-mail works: invites, "
        "password resets and Inbox e-mails can be sent.\n\n"
        f"Server: {base_url}\n"
        f"Mail server: {settings.smtp_host.strip()}:{settings.smtp_port} ({security(settings)})\n"
    )
    return subject, text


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


def _run_group(db: Any, n: Any) -> dict[str, Any] | None:
    """The run group text of a folded run item (None for other items and single runs)."""
    if n.reason != "run" or n.event is None:
        return None
    from cairn import notify

    return notify.run_group_alert(db, n.project_id, notify.run_group_of_event(db, n.event))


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
        group = _run_group(db, n) if p is not None else None
        if group:  # 0.2.0: one item per run group; the text is computed now (cairn.notify)
            url = f"{base}/p/{p.slug}/runs?group={quote(group['name'], safe='')}"
            lines.append(f"- Runs in {group['name']}: {group['text']}")
        else:
            lines.append(f"- {head}: {ev.summary}")
        lines.append(f"  {name + ' · ' if name else ''}{p.name if p else ''}")
        lines.append(f"  {url}")
    more = len(items) - MAX_ITEMS
    if more > 0:
        lines.append(f"- … and {more} more in your Inbox")
    count = len(items)
    if mode == "now" and count == 1:
        one = _run_group(db, items[0])
        summary = f"Runs in {one['name']}: {one['text']}" if one else items[0].event.summary
        subject = f"Cairn: {summary}"[:150]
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
        except MailError:  # already logged (without the password); try the others
            continue
        except Exception as e:  # noqa: BLE001 - one bad address must not stop the others
            log.warning("mail: could not send to user %s: %s", mail.user_id, explain(e, s))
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
