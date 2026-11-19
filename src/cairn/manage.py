"""Server admin commands that work directly on the database (run them on the server).

    python -m cairn.manage add-user ada@example.org --name "Ada Lovelace"
    python -m cairn.manage set-password ada@example.org

In Docker: `docker compose exec cairn python -m cairn.manage add-user ...`.
Use add-user to create accounts when sign-up is turned off (CAIRN_ALLOW_SIGNUP=false).
The password is asked for (hidden); with --password-stdin it is read from standard input.
"""

from __future__ import annotations

import getpass
import sys
from typing import Annotated

import typer
from pydantic import ValidationError
from sqlalchemy import func, select

from cairn.auth import hash_password
from cairn.config import get_settings
from cairn.db import session_scope
from cairn.schemas.core import RegisterIn

app = typer.Typer(
    help="Cairn server admin commands (direct database access).", no_args_is_help=True
)


def _prepare() -> None:
    from cairn.demo import _prepare_schema

    _prepare_schema(get_settings())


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
) -> None:
    """Set a new password for a user (for example when they forgot it)."""
    from cairn.models.core import User

    password = _read_password(password_stdin)
    if len(password) < 8:
        typer.secho("The password needs at least 8 characters.", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    _prepare()
    pw_hash = hash_password(password)
    with session_scope(write=True) as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            typer.secho(f"No user with email {email}.", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        user.password_hash = pw_hash
    typer.echo(f"Changed the password of {user.email}.")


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


if __name__ == "__main__":
    app()
