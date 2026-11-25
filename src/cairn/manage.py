"""Server admin commands that work directly on the database (run them on the server).

    python -m cairn.manage add-user ada@example.org --name "Ada Lovelace" --admin
    python -m cairn.manage list-users
    python -m cairn.manage set-password ada@example.org     # also logs out everywhere
    python -m cairn.manage disable-user ada@example.org     # enable-user to undo
    python -m cairn.manage revoke-sessions ada@example.org
    python -m cairn.manage backup /backups --keep 14
    python -m cairn.manage rotate-secrets                   # after changing CAIRN_SECRET_KEY
    python -m cairn.manage test-mail you@example.org        # send one test e-mail (CAIRN_SMTP_*)

In Docker: `docker compose exec cairn python -m cairn.manage add-user ...`.
Use add-user to create accounts when sign-up is closed (CAIRN_SIGNUP_MODE=closed): the first
admin is made this way. The password is asked for (hidden); with --password-stdin it is read from
standard input.
"""

from __future__ import annotations

import getpass
import sys
from typing import Annotated

import typer
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update

from cairn.auth import hash_password, password_problem
from cairn.config import get_settings
from cairn.db import session_scope, utcnow
from cairn.schemas.core import RegisterIn

app = typer.Typer(
    help="Cairn server admin commands (direct database access).", no_args_is_help=True
)


def _prepare() -> None:
    from cairn.demo import _prepare_schema

    _prepare_schema(get_settings())


def _fail(message: str) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _user(db, email: str):  # noqa: ANN001, ANN202
    from cairn.models.core import User

    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        _fail(f"No user with email {email}.")
    return user


def _end_sessions(db, user_id: str, *, tokens: bool) -> tuple[int, int]:  # noqa: ANN001
    """Delete all browser sessions of a user (and revoke their API tokens). Returns counts."""
    from cairn.models.core import ApiToken, UserSession

    n_sessions = db.execute(delete(UserSession).where(UserSession.user_id == user_id)).rowcount
    n_tokens = 0
    if tokens:
        n_tokens = db.execute(
            update(ApiToken)
            .where(ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        ).rowcount
    return int(n_sessions or 0), int(n_tokens or 0)


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Password (8+ characters): ")
    if getpass.getpass("Repeat the password: ") != first:
        typer.secho("The passwords are not the same.", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    return first


@app.command("add-user")
def add_user(
    email: Annotated[str, typer.Argument(help="Email of the new user")],
    name: Annotated[str, typer.Option("--name", "-n", help="Full name")],
    admin: Annotated[bool, typer.Option("--admin", help="Make the user a server admin")] = False,
    password_stdin: Annotated[
        bool, typer.Option("--password-stdin", help="Read the password from standard input")
    ] = False,
) -> None:
    """Create a user account (also when sign-up is turned off)."""
    from cairn.models.core import User

    password = _read_password(password_stdin)
    try:
        body = RegisterIn(email=email, name=name, password=password)
    except ValidationError as e:
        typer.secho(f"Invalid input: {e.errors()[0]['msg']}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from None
    if problem := password_problem(body.password, body.email):
        _fail(problem)
    _prepare()
    pw_hash = hash_password(body.password)
    with session_scope(write=True) as db:
        if db.scalar(select(User.id).where(User.email == body.email)) is not None:
            typer.secho(f"A user with email {body.email} exists.", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        first = (db.scalar(select(func.count()).select_from(User)) or 0) == 0
        db.add(
            User(
                email=body.email,
                name=body.name.strip(),
                password_hash=pw_hash,
                is_admin=admin or first,
            )
        )
    typer.echo(f"Created user {body.email}. An owner can now add them to projects in Settings.")


@app.command("set-password")
def set_password(
    email: Annotated[str, typer.Argument(help="Email of the user")],
    password_stdin: Annotated[
        bool, typer.Option("--password-stdin", help="Read the password from standard input")
    ] = False,
    keep_tokens: Annotated[
        bool, typer.Option("--keep-tokens", help="Do not revoke the user's API tokens")
    ] = False,
) -> None:
    """Set a new password for a user (for example when they forgot it). This logs the user out
    everywhere and revokes their API tokens (unless --keep-tokens)."""
    password = _read_password(password_stdin)
    if problem := password_problem(password, email):
        _fail(problem)
    _prepare()
    pw_hash = hash_password(password)
    with session_scope(write=True) as db:
        user = _user(db, email)
        user.password_hash = pw_hash
        n_sessions, n_tokens = _end_sessions(db, user.id, tokens=not keep_tokens)
        address = user.email
    typer.echo(
        f"Changed the password of {address}. Ended {n_sessions} session(s)"
        + ("" if keep_tokens else f" and revoked {n_tokens} API token(s)")
        + "."
    )


@app.command("list-users")
def list_users() -> None:
    """Show all accounts: email, name, admin, turned off, last login."""
    from cairn.models.core import User, UserSession

    _prepare()
    with session_scope() as db:
        last = dict(
            db.execute(
                select(UserSession.user_id, func.max(UserSession.created_at)).group_by(
                    UserSession.user_id
                )
            ).all()
        )
        users = list(db.scalars(select(User).order_by(User.created_at)))
        if not users:
            typer.echo("No users yet. Create the first admin with: add-user <email> --admin")
            return
        for u in users:
            flags = []
            if u.is_admin:
                flags.append("admin")
            if u.disabled_at is not None:
                flags.append(f"turned off {u.disabled_at:%Y-%m-%d}")
            seen = last.get(u.id)
            seen_text = f"last login {seen:%Y-%m-%d}" if seen else "no active session"
            extra = f" [{', '.join(flags)}]" if flags else ""
            typer.echo(f"{u.email}\t{u.name}\t{seen_text}{extra}")


def _set_disabled(email: str, disabled: bool) -> None:
    _prepare()
    with session_scope(write=True) as db:
        user = _user(db, email)
        address = user.email
        if disabled:
            if user.disabled_at is None:
                user.disabled_at = utcnow()
            n_sessions, n_tokens = _end_sessions(db, user.id, tokens=False)
        else:
            user.disabled_at = None
    if disabled:
        typer.echo(
            f"Turned off {address}: they cannot log in, and their {n_sessions} session(s) and "
            "API tokens stop working. Undo with enable-user."
        )
    else:
        typer.echo(f"Turned on {address} again. Their old API tokens work again.")


@app.command("disable-user")
def disable_user(email: Annotated[str, typer.Argument(help="Email of the user")]) -> None:
    """Turn an account off: no login, sessions end, API tokens and agents stop working.
    Nothing they wrote is deleted."""
    _set_disabled(email, True)


@app.command("enable-user")
def enable_user(email: Annotated[str, typer.Argument(help="Email of the user")]) -> None:
    """Turn an account on again."""
    _set_disabled(email, False)


@app.command("revoke-sessions")
def revoke_sessions(
    email: Annotated[str, typer.Argument(help="Email of the user")],
    tokens: Annotated[
        bool, typer.Option("--tokens", help="Also revoke all API tokens of the user")
    ] = False,
) -> None:
    """Log a user out everywhere (for example after a lost laptop)."""
    _prepare()
    with session_scope(write=True) as db:
        user = _user(db, email)
        n_sessions, n_tokens = _end_sessions(db, user.id, tokens=tokens)
        address = user.email
    msg = f"Ended {n_sessions} session(s) of {address}"
    typer.echo(msg + (f" and revoked {n_tokens} API token(s)." if tokens else "."))


@app.command("backup")
def backup(
    dest: Annotated[str, typer.Argument(help="Folder for the backups, e.g. /backups")],
    keep: Annotated[int, typer.Option("--keep", help="How many backups to keep")] = 14,
) -> None:
    """Make one backup (database, attachments, project folders) and keep the last N."""
    from cairn import backup as backup_mod

    try:
        folder = backup_mod.run(dest, keep=keep)
    except backup_mod.BackupError as e:
        _fail(str(e))
    typer.echo(f"Backup written to {folder}")


@app.command("rotate-secrets")
def rotate_secrets() -> None:
    """Re-encrypt the stored GitHub and W&B tokens with the current CAIRN_SECRET_KEY.

    First set the new CAIRN_SECRET_KEY and put the old key in CAIRN_SECRET_KEY_PREVIOUS, run this,
    then remove CAIRN_SECRET_KEY_PREVIOUS."""
    from cairn.secrets import rotate_all

    _prepare()
    with session_scope(write=True) as db:
        done, bad = rotate_all(db)
    typer.echo(f"Re-encrypted {done} secret(s).")
    if bad:
        typer.secho(
            f"{bad} secret(s) could not be read with the current or previous key. Their owners "
            "must enter them again.",
            fg=typer.colors.YELLOW,
            err=True,
        )


@app.command("set-email")
def set_email(
    old: Annotated[str, typer.Argument(help="Current email of the user")],
    new: Annotated[str, typer.Argument(help="New email")],
) -> None:
    """Change the email of a user. Use it for a placeholder account that a rebuild made for a
    person who was not on this server (`<id>@restored.cairn.local`), then `set-password`."""
    from cairn.models.core import User

    new_email = new.strip().lower()
    if "@" not in new_email or len(new_email) > 320:
        typer.secho("Give a valid email.", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    _prepare()
    with session_scope(write=True) as db:
        user = db.scalar(select(User).where(User.email == old.strip().lower()))
        if user is None:
            typer.secho(f"No user with email {old}.", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        if db.scalar(select(User.id).where(User.email == new_email)) is not None:
            typer.secho(f"A user with email {new_email} exists.", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        user.email = new_email
    typer.echo(f"Changed the email to {new_email}.")


@app.command("test-mail")
def test_mail(
    to: Annotated[str, typer.Argument(help="Send the test e-mail to this address")],
) -> None:
    """Send one test e-mail with the current CAIRN_SMTP_* settings. Prints the exact SMTP error
    when it fails (never the password)."""
    from cairn import mail
    from cairn.config import public_base_url

    s = get_settings()
    address = to.strip()
    if "@" not in address:
        _fail("Give a valid e-mail address.")
    if not s.smtp_enabled:
        _fail("E-mail is not set up: CAIRN_SMTP_HOST is empty (see docs/DEPLOY.md).")
    status = mail.smtp_status(s)
    if status["problem"]:
        _fail(status["problem"])
    typer.echo(f"Mail server: {status['host']}:{status['port']} ({status['security']})")
    login = s.smtp_user.strip() or "(none)"
    typer.echo(f"Login:       {login}, password {'set' if status['password_set'] else 'NOT set'}")
    typer.echo(f"From:        {status['sender']}")
    if s.admin_email.strip():
        typer.echo(f"Reply-To:    {s.admin_email.strip()}")
    warnings = []
    if not s.smtp_from.strip():
        warnings.append(
            "CAIRN_SMTP_FROM is empty: set the sender your mail service verified, "
            'e.g. "Cairn <noreply@example.org>".'
        )
    if not s.base_url.strip():
        warnings.append("CAIRN_BASE_URL is empty: links in e-mails may point to the wrong place.")
    for w in warnings:
        typer.secho(f"Warning: {w}", fg=typer.colors.YELLOW, err=True)
    subject, text = mail.sample_text(public_base_url(s), s)
    typer.echo(f"Sending a test e-mail to {address} ...")
    try:
        mail.send_email(address, subject, text, s)
    except mail.MailError as e:
        _fail(f"Failed: {e}")
    typer.secho(
        f"Sent: the mail server accepted the e-mail for {address}. "
        "Check that inbox (and its spam folder).",
        fg=typer.colors.GREEN,
    )


if __name__ == "__main__":
    app()
