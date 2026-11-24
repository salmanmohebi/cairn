"""Hide internal paths and machine details from people outside the team (PLAN A7).

A public project can be read by anyone, a guest sees only some items, and a share link shows
items to people without an account. None of them needs to know where the team keeps its data
on the cluster, or which host and Slurm job ran a step. Members (viewer and up) and their agents
see everything.

    redact_for(actor, obj, kind, role=ctx.role)        # in an API route
    redact_for(actor, obj, kind, db=db, project=p)     # role looked up here
    redact_for(None, obj, kind)                        # share links, anonymous export

`obj` is a pydantic model or a dict (or a list of them); it is changed in place and returned.
Hidden text fields become "", hidden maps become {}, and hidden keys inside `environment` are
removed, so the response still matches its schema.

What is hidden, by kind:
  location  root, access_note
  pointer   full_path, location.root; an absolute `path` keeps only its file name ("…/x.nc")
  step      cwd, env (environment variables, host names)
  run       environment.host, environment.slurm_job_id; and the run's `steps` as steps
  dataset   the dataset's `pointers` and `locations`, when a response includes them
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from cairn.enums import ROLE_RANK

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from cairn.auth import Actor
    from cairn.models.core import Project

# Roles that see internal details: every member except guests.
INSIDER_ROLES = frozenset(r for r in ROLE_RANK if r != "guest")

_UNSET: Any = object()

# kind -> fields that become empty
_EMPTY: dict[str, tuple[str, ...]] = {
    "location": ("root", "access_note"),
    "pointer": ("full_path",),
    "step": ("cwd", "env"),
    "run": ("output_tail", "patch"),  # they may name paths and hosts
}
# run.environment keys that name machines or jobs
RUN_ENV_HIDDEN = ("host", "slurm_job_id")
KINDS = frozenset({"location", "pointer", "step", "run", "dataset"})

_WINDOWS_ABS = re.compile(r"^[A-Za-z]:[\\/]")


def is_insider(role: str | None) -> bool:
    """True for members that may see internal paths (viewer, commenter, editor, owner)."""
    return role in INSIDER_ROLES


def needs_redaction(
    actor: Actor | None,
    *,
    role: str | None = _UNSET,
    db: Session | None = None,
    project: Project | None = None,
) -> bool:
    """True when `actor` is outside the team: no actor (share link), anonymous, a guest, or a
    logged-in person who is not a member (public project). Pass `role` when the caller already
    knows it (ProjectContext.role); otherwise `db` and `project`."""
    if actor is None or actor.user is None:
        return True
    if role is _UNSET:
        if db is None or project is None:
            raise ValueError("needs_redaction needs role=, or db= and project=")
        from cairn.permissions import project_role

        role = project_role(db, project, actor)
    return not is_insider(role)


def redact_for(
    actor: Actor | None,
    obj: Any,
    kind: str,
    *,
    role: str | None = _UNSET,
    db: Session | None = None,
    project: Project | None = None,
) -> Any:
    """Return `obj` with internal paths hidden when `actor` is outside the team (see module
    doc). Members get `obj` back unchanged."""
    if kind not in KINDS:
        raise ValueError(f"Unknown kind {kind!r}")
    if not needs_redaction(actor, role=role, db=db, project=project):
        return obj
    return redact(obj, kind)


def redact(obj: Any, kind: str) -> Any:
    """Hide internal paths in `obj` without asking who reads it (the caller decided)."""
    if obj is None:
        return obj
    if isinstance(obj, list | tuple):
        for item in obj:
            redact(item, kind)
        return obj
    for name in _EMPTY.get(kind, ()):
        if _has(obj, name):
            _set(obj, name, {} if isinstance(_get(obj, name), dict) else "")
    if kind == "pointer":
        path = _get(obj, "path")
        if isinstance(path, str) and is_absolute(path):
            _set(obj, "path", short_path(path))
        loc = _get(obj, "location")
        if loc is not None and _has(loc, "root"):
            _set(loc, "root", "")
    elif kind == "run":
        env = _get(obj, "environment")
        if isinstance(env, dict):
            # a new dict: never change the JSON of a loaded row
            _set(obj, "environment", {k: v for k, v in env.items() if k not in RUN_ENV_HIDDEN})
        steps = _get(obj, "steps")
        if isinstance(steps, list):
            redact(steps, "step")
    elif kind == "dataset":
        redact(_get(obj, "pointers"), "pointer")
        redact(_get(obj, "locations"), "location")
    return obj


def is_absolute(path: str) -> bool:
    """A path that names a place on some machine: /x, ~/x, C:\\x, \\\\server\\x, file://."""
    p = path.strip()
    return p.startswith(("/", "~", "\\\\", "file:")) or bool(_WINDOWS_ABS.match(p))


def short_path(path: str) -> str:
    """Only the last part of a path: "/scratch/team/era5/2020.nc" -> "…/2020.nc"."""
    name = re.split(r"[\\/]", path.rstrip("/\\"))[-1]
    return f"…/{name}" if name else "…"


# ------------------------------------------------------------------ dict / model access


def _has(obj: Any, name: str) -> bool:
    if isinstance(obj, dict):
        return name in obj
    return hasattr(obj, name)


def _get(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _set(obj: Any, name: str, value: Any) -> None:
    if isinstance(obj, dict):
        obj[name] = value
    else:
        setattr(obj, name, value)
