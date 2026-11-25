"""`cairn agent ...`, `cairn brief`, `cairn wrap-up` and `cairn hook ...` (functional plan item 5).

One command connects an agent to a Cairn project and installs lifecycle hooks, so the briefing
and the wrap-up happen by default instead of depending on a rule the agent may forget:

    cairn login --url https://cairn.example.org      # once, with your personal token
    cairn agent setup --client claude-code --project my-project
    cairn agent check                                # what this agent's session leaves open
    cairn agent remove --client claude-code          # undo the setup (hooks, MCP entry, rules)

    cairn brief [--short|--full|--primer] [--json]   # the briefing (REST twin of MCP briefing)
    cairn wrap-up -m "what I did" --next "..." --check result:12
    cairn hook session-start|pre-compact|stop|session-end   # called by the agent's hooks

`cairn agent setup` (1) makes an agent and a "log" token with your login (no copy-paste) and
keeps the token in the OS keychain (when the optional `keyring` package is there) or in
`~/.config/cairn/agent-<project>-<name>-<server hash>.token` (0600; the hash ties it to one
server), never in a repo file; (2) adds the MCP
server with `?tools=core`; for Claude Code the token comes from a `headersHelper`
(`cairn agent headers`), so no token is in any config file or environment variable; (3) writes
the hooks (merged, idempotent: running it twice changes nothing); (4) adds the agent rules to
CLAUDE.md / AGENTS.md between `<!-- cairn -->` markers; (5) checks the login and pings the MCP
server. `--dry-run` prints what would change and writes nothing (not even on the server).

Hooks never break the agent: `cairn hook` always exits 0 within about 3 seconds and prints
nothing when Cairn cannot be reached.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer

from cairn import cli
from cairn.cli import Api, CliError, call, fail, load_config, proj, save_config

agent_app = typer.Typer(
    help="Connect an AI agent (Claude Code, Codex, Cursor) to Cairn: setup, check, remove.",
    no_args_is_help=True,
)

CLIENTS = ("claude-code", "codex", "cursor")
HOOK_EVENTS = ("session-start", "pre-compact", "stop", "session-end")
MARK_START = "<!-- cairn -->"
MARK_END = "<!-- /cairn -->"
KEYRING_SERVICE = "cairn-agent"
HOOK_TIMEOUT_S = 2.5
SESSION_PREFIX = {"claude-code": "claude", "codex": "codex", "cursor": "cursor"}
# hook event names of each client -> our event
CLAUDE_EVENTS = {
    "SessionStart": "session-start",
    "PreCompact": "pre-compact",
    "Stop": "stop",
    "SessionEnd": "session-end",
}
CURSOR_EVENTS = {
    "sessionStart": "session-start",
    "preCompact": "pre-compact",
    "stop": "stop",
    "sessionEnd": "session-end",
}

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from config)")
]


# --------------------------------------------------------------------------- the agent token


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "agent"


def _url_tag(url: str) -> str:
    import hashlib

    return hashlib.sha256(url.rstrip("/").lower().encode()).hexdigest()[:10]


def token_file(slug: str, name: str, url: str | None = None) -> Path:
    """The private token file of an agent. With `url` the name carries a hash of the server
    address, so a token kept for one Cairn server is never read for another one."""
    tag = f"-{_url_tag(url)}" if url else ""
    return cli.config_path().parent / f"agent-{_safe(slug)}-{_safe(name)}{tag}.token"


def _keyring() -> Any | None:
    if os.environ.get("CAIRN_NO_KEYRING"):
        return None
    try:
        import keyring  # optional dependency

        return keyring
    except Exception:  # noqa: BLE001 - not installed or no backend
        return None


def store_token(url: str, slug: str, name: str, token: str) -> str:
    """Keep the agent token outside every repo: the OS keychain, else a 0600 file. Returns
    where it went (for the message)."""
    url = url.rstrip("/")  # the same key stored_token reads
    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(KEYRING_SERVICE, f"{url}#{slug}#{name}", token)
            return "the OS keychain"
        except Exception:  # noqa: BLE001 - no usable backend: use the file
            pass
    path = token_file(slug, name, url)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token.strip() + "\n")  # the server is in the file name
    os.chmod(path, 0o600)
    return str(path)


def stored_token(url: str, slug: str, name: str) -> str | None:
    """The token `cairn agent setup` kept for this server, project and agent (keychain or
    file), never the CAIRN_AGENT_TOKEN environment variable. The file name carries a hash of
    the server address, so a token kept for another server is never read here."""
    url = url.rstrip("/")
    kr = _keyring()
    if kr is not None:
        try:
            value = kr.get_password(KEYRING_SERVICE, f"{url}#{slug}#{name}")
            if value:
                return value.strip()
        except Exception:  # noqa: BLE001
            pass
    try:
        lines = token_file(slug, name, url).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    token = lines[0].strip() if lines else ""
    return token or None


def load_token(url: str, slug: str, name: str) -> str | None:
    """The agent token for (server, project, agent): the stored one first; CAIRN_AGENT_TOKEN
    (set in the shell for Codex / Cursor, maybe for another project) only when none is kept."""
    found = stored_token(url, slug, name)
    if found:
        return found
    env = os.environ.get("CAIRN_AGENT_TOKEN")
    return env.strip() if env and env.strip() else None


def _agents_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    value = cfg.get("agents")
    return value if isinstance(value, dict) else {}


def agent_name_for(cfg: dict[str, Any], slug: str, name: str | None = None) -> str | None:
    """The agent set up for this project (the newest `cairn agent setup`), or `name`."""
    if name:
        return name
    if os.environ.get("CAIRN_AGENT"):
        return os.environ["CAIRN_AGENT"]
    entry = _agents_cfg(cfg).get(slug)
    return entry.get("name") if isinstance(entry, dict) else None


def _url_and_slug(
    project: str | None, need_project: bool = True
) -> tuple[str, str, dict[str, Any]]:
    cfg = load_config()
    url = (os.environ.get("CAIRN_URL") or cfg.get("url") or "").rstrip("/")
    slug = project or os.environ.get("CAIRN_PROJECT") or cfg.get("project") or ""
    if not url:
        fail("Not logged in. Run: cairn login --url URL")
    if need_project and not slug:
        fail("No project. Pass --project SLUG or run: cairn use SLUG")
    return url, slug, cfg


def agent_token_for(url: str, slug: str) -> str | None:
    """The token of the agent named in $CAIRN_AGENT (set by the SessionStart hook in the agent's
    shell) for this project, or None. cairn.cli's `connection()` can use it so an agent's
    `cairn` commands act as the agent, not as its person."""
    name = os.environ.get("CAIRN_AGENT")
    if not name or not url or not slug:
        return None
    return load_token(url.rstrip("/"), slug, name)


def agent_api(project: str | None, name: str | None = None) -> tuple[Api, str]:
    """An Api with this project's agent token (from `cairn agent setup`), else the login token."""
    url, slug, cfg = _url_and_slug(project)
    agent = agent_name_for(cfg, slug, name)
    token = load_token(url, slug, agent) if agent else os.environ.get("CAIRN_AGENT_TOKEN")
    token = token or os.environ.get("CAIRN_TOKEN") or cfg.get("token")
    if not token:
        fail("No token. Run: cairn login --url URL, then cairn agent setup")
    api = Api(url, token)
    key = os.environ.get("CAIRN_SESSION")
    if key:
        api.client.headers["X-Cairn-Session"] = key
    win = window_id()
    if win:  # the same id the MCP headersHelper of this window sends
        api.client.headers["X-Cairn-Window"] = win
    return api, slug


# --------------------------------------------------------------------------- brief / wrap-up


def register(app: typer.Typer) -> None:
    """Called by cairn.cli: adds `cairn agent`, `cairn brief`, `cairn wrap-up`, `cairn hook`."""
    app.add_typer(agent_app, name="agent")
    app.command("brief")(brief)
    app.command("wrap-up")(wrap_up)
    app.command("hook", hidden=False)(hook)


def brief(
    project: ProjectOpt = None,
    short: Annotated[bool, typer.Option("--short", help="At most 15 lines.")] = False,
    full: Annotated[
        bool, typer.Option("--full", help="Add the overview and Where we stand.")
    ] = False,
    primer: Annotated[
        bool, typer.Option("--primer", help="Only the newcomer primer (at most 20 lines).")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    session: Annotated[
        str | None, typer.Option(help="Session key of this window (default $CAIRN_SESSION).")
    ] = None,
    agent: Annotated[str | None, typer.Option(help="Agent name (default: from setup).")] = None,
) -> None:
    """The briefing for a work session (the same as the MCP tool `briefing`)."""
    api, slug = agent_api(project, agent)
    detail = "primer" if primer else ("full" if full else ("short" if short else "concise"))
    params: dict[str, Any] = {"detail": detail, "format": "json" if as_json else "text"}
    key = session or os.environ.get("CAIRN_SESSION")
    if key:
        params["session"] = key
    if as_json:
        out = call(lambda: api.get(proj(slug, "/briefing"), params=params))
        typer.echo(json.dumps(out, indent=2, default=str))
        return
    typer.echo(call(lambda: api.text(proj(slug, "/briefing"), params=params)).rstrip())


def wrap_up(
    message: Annotated[
        str | None, typer.Option("--message", "-m", help="The wrap-up note: done, open, check.")
    ] = None,
    project: ProjectOpt = None,
    done: Annotated[
        list[str] | None, typer.Option("--done", help="What you finished (repeat).")
    ] = None,
    next_: Annotated[
        list[str] | None, typer.Option("--next", help="What the next session does first (repeat).")
    ] = None,
    open_: Annotated[
        list[str] | None, typer.Option("--open", help="What is still open (repeat).")
    ] = None,
    check: Annotated[
        list[str] | None, typer.Option("--check", help="A ref a person should check (repeat).")
    ] = None,
    for_agent: Annotated[str | None, typer.Option(help="The handoff is for this agent.")] = None,
    auto: Annotated[
        bool, typer.Option("--auto", help="Write the automatic note (only when there is none).")
    ] = False,
    session: Annotated[
        str | None, typer.Option(help="Session key (default $CAIRN_SESSION).")
    ] = None,
    agent: Annotated[str | None, typer.Option(help="Agent name (default: from setup).")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """End your agent work session with a wrap-up note (MCP: wrap_up_session)."""
    if not auto and not (message or "").strip():
        fail('Give a note: cairn wrap-up -m "what I did, what is open, what to check"')
    api, slug = agent_api(project, agent)
    body: dict[str, Any] = {"note": message or "", "auto": auto}
    for key, value in (("done", done), ("next", next_), ("open", open_), ("check", check)):
        if value:
            body[key] = value
    if for_agent:
        body["for_agent"] = for_agent
    key = session or os.environ.get("CAIRN_SESSION")
    if key:
        body["session"] = key
    out = call(lambda: api.post(proj(slug, "/agent-sessions/current/wrap-up"), json=body)) or {}
    if as_json:
        typer.echo(json.dumps(out, indent=2, default=str))
        return
    if out.get("skipped"):
        typer.echo(f"Nothing written: {out.get('why')}.")
        return
    if out.get("offline"):
        typer.secho("Cairn not reachable: the wrap-up was saved locally. Send it with: cairn sync",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
        return
    typer.echo(
        f"Wrapped up session {out.get('session')}: {out.get('did') or out.get('note') or ''}"
    )
    for item in out.get("still_open") or []:
        typer.secho(
            f"  still open: {item['ref']}: {item['why']} -> {item['fix']}", fg=typer.colors.YELLOW
        )
    if out.get("url"):
        typer.echo(out["url"])


@agent_app.command("check")
def agent_check(
    project: ProjectOpt = None,
    session: Annotated[
        str | None, typer.Option(help="Session key (default $CAIRN_SESSION).")
    ] = None,
    agent: Annotated[str | None, typer.Option(help="Agent name (default: from setup).")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """What your agent session leaves open (MCP: check_my_session). Exit 1 when something
    blocks the end of the session (a running step, a stale run, no wrap-up)."""
    api, slug = agent_api(project, agent)
    params = {}
    key = session or os.environ.get("CAIRN_SESSION")
    if key:
        params["session"] = key
    out = call(lambda: api.get(proj(slug, "/agent-sessions/current/check"), params=params)) or {}
    if as_json:
        typer.echo(json.dumps(out, indent=2, default=str))
    else:
        items = out.get("items") or []
        if not out.get("session"):
            typer.echo(out.get("note") or "No session yet.")
        elif not items:
            typer.echo(f"Session {out['session']}: nothing is left open.")
        else:
            typer.echo(f"Session {out['session']}:")
            for x in items:
                mark = "blocking" if x["blocking"] else "note"
                typer.echo(f"  [{mark}] {x['ref']}: {x['why']}\n      fix: {x['fix']}")
    if out.get("blocking"):
        raise typer.Exit(1)


# --------------------------------------------------------------------------- the agent window

# processes between the agent client (Claude Code, Codex ...) and `cairn`: shells and launchers
_WRAPPERS = frozenset(
    {"sh", "bash", "zsh", "dash", "fish", "ksh", "tcsh", "csh", "env", "uv", "uvx", "cairn",
     "timeout", "nice", "nohup", "direnv", "mise", "asdf", "pyenv", "rtx", "xargs"}
)  # fmt: skip


def _is_wrapper(comm: str) -> bool:
    base = os.path.basename(comm.strip()).lstrip("-").lower()
    return base in _WRAPPERS or base.startswith("python")


def _process_table() -> dict[int, tuple[int, str, str]]:
    """pid -> (parent pid, start time, command) from `ps` (empty when there is no `ps`)."""
    try:
        out = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,lstart=,comm="],
            capture_output=True,
            text=True,
            timeout=3,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    table: dict[int, tuple[int, str, str]] = {}
    for line in out.splitlines():
        parts = line.split(None, 7)  # pid ppid Wed Nov 25 10:11:12 2026 command
        if len(parts) < 8 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        table[int(parts[0])] = (int(parts[1]), " ".join(parts[2:7]), parts[7])
    return table


def window_id(
    table: dict[int, tuple[int, str, str]] | None = None, pid: int | None = None
) -> str | None:
    """An id of the agent window this `cairn` runs in: the nearest parent process that is not a
    shell or launcher (the Claude Code process), with its start time. The SessionStart hook and
    the MCP headersHelper of one window get the same id, a second window another one, so the
    server keeps the two windows' MCP calls apart (header X-Cairn-Window). $CAIRN_WINDOW wins."""
    import hashlib

    given = os.environ.get("CAIRN_WINDOW")
    if given:
        return re.sub(r"[^A-Za-z0-9._:-]", "", given)[:64] or None
    if table is None:
        if os.name != "posix":
            return None
        table = _process_table()
    me = os.getpid() if pid is None else pid
    cur = table.get(me, (os.getppid() if pid is None else 0, "", ""))[0]
    seen: set[int] = set()
    while cur > 1 and cur in table and cur not in seen:
        seen.add(cur)
        parent, started, comm = table[cur]
        if not _is_wrapper(comm):
            digest = hashlib.sha256(f"{cur} {started}".encode()).hexdigest()[:16]
            return f"w{digest}"
        cur = parent
    return None


# --------------------------------------------------------------------------- hooks


def _hook_input() -> dict[str, Any]:
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        text = sys.stdin.read()
    except Exception:  # noqa: BLE001
        return {}
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _session_key(client: str, data: dict[str, Any]) -> str | None:
    sid = data.get("session_id") or data.get("conversation_id")
    if not sid:
        return os.environ.get("CAIRN_SESSION") or None
    key = f"{SESSION_PREFIX.get(client, 'agent')}-{sid}"
    return re.sub(r"[^A-Za-z0-9._:-]", "", key)[:100] or None


def _state_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cairn" / "hooks"


def _hook_api(project: str | None, name: str | None, key: str | None) -> tuple[Api, str] | None:
    cfg = load_config()
    url = (os.environ.get("CAIRN_URL") or cfg.get("url") or "").rstrip("/")
    slug = project or os.environ.get("CAIRN_PROJECT") or cfg.get("project") or ""
    if not url or not slug:
        return None
    agent = agent_name_for(cfg, slug, name)
    token = (load_token(url, slug, agent) if agent else None) or os.environ.get("CAIRN_AGENT_TOKEN")
    if not token:
        return None
    api = Api(url, token)
    try:
        api.client.timeout = httpx.Timeout(HOOK_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - a test client
        pass
    if key:
        api.client.headers["X-Cairn-Session"] = key
    win = window_id()
    if win:  # the same id the MCP headersHelper of this window sends
        api.client.headers["X-Cairn-Window"] = win
    return api, slug


def _emit(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _write_env_file(key: str | None, slug: str | None, agent: str | None = None) -> None:
    """Env for the agent's shell (Claude Code runs this file before each Bash command): the
    session key, the project and the agent name. Never the token: `cairn` reads the agent's
    token from the keychain or its private file by the name in CAIRN_AGENT."""
    path = os.environ.get("CLAUDE_ENV_FILE")
    if not path or not key:
        return
    lines = [f"export CAIRN_SESSION={shlex.quote(key)}"]
    if slug and not os.environ.get("CAIRN_PROJECT"):
        lines.append(f"export CAIRN_PROJECT={shlex.quote(slug)}")
    if agent and not os.environ.get("CAIRN_AGENT"):
        lines.append(f"export CAIRN_AGENT={shlex.quote(agent)}")
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        pass


def _block_reason(items: list[dict[str, Any]]) -> str:
    parts = []
    for x in items:
        if x["kind"] == "no_wrap_up":
            parts.append("no wrap-up")
        elif x["kind"] == "step_running":
            parts.append(f"{x['ref']} still running")
        elif x["kind"] == "run_running_stale":
            parts.append(f"{x['ref']} still running with no update")
        else:
            parts.append(f"{x['ref']}: {x['why']}")
    return (
        "Cairn: " + "; ".join(parts[:5]) + ". Finish them (finish_step, register_run with the "
        "final status) or call wrap_up_session(note, next=[...]) (CLI: cairn wrap-up -m ...). "
        "If the work goes on, say so in the wrap-up."
    )


def _open_ids_text(api: Api, slug: str, key: str | None) -> str:
    """'Cairn ids to keep: project, session' and the open steps and runs (empty: no session)."""
    params = {"session": key} if key else {}
    out = api.get(proj(slug, "/agent-sessions/current/check"), params=params) or {}
    if not out.get("session"):
        return ""
    lines = [
        f"Keep these Cairn ids in the summary: project {slug}, session {key or out['session']}."
    ]
    for x in out.get("items") or []:
        if x["kind"] != "no_wrap_up":
            lines.append(f"- {x['ref']}: {x['why']} (fix: {x['fix']})")
    return "\n".join(lines)


def run_hook(event: str, client: str, project: str | None, name: str | None) -> None:
    """The body of `cairn hook`; any error is swallowed (hooks must never break the agent)."""
    data = _hook_input()
    key = _session_key(client, data)
    conn = _hook_api(project, name, key)
    slug = conn[1] if conn else (project or os.environ.get("CAIRN_PROJECT"))
    if event == "session-start":
        agent = agent_name_for(load_config(), slug or "", name) if slug else name
        _write_env_file(key, slug, agent)
        if conn is None:
            return
        api, slug = conn
        params = {"detail": "short", "format": "text", "tools": "core"}
        if key:
            params["session"] = key
        text = api.text(proj(slug, "/briefing"), params=params).strip()
        if data.get("source") == "compact":
            # Claude Code drops PreCompact output; SessionStart runs again after a compaction
            # (source "compact") and its context is kept: put the open ids back here.
            keep = _open_ids_text(api, slug, key)
            if keep:
                text = f"{keep}\n\n{text}"
        if client == "cursor":
            env = {"CAIRN_SESSION": key or "", "CAIRN_PROJECT": slug}
            agent = agent_name_for(load_config(), slug, name)
            if agent:
                env["CAIRN_AGENT"] = agent
            _emit({"additional_context": text, "env": env})
        else:
            _emit(
                {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
            )
        return
    if conn is None:
        return
    api, slug = conn
    params = {"session": key} if key else {}
    if event == "pre-compact":
        # Shown in the transcript only (Claude Code does not add PreCompact output to the
        # summary); the ids come back with the SessionStart hook of source "compact".
        if client == "cursor":
            return
        keep = _open_ids_text(api, slug, key)
        if keep:
            sys.stdout.write(keep + "\n")
        return
    if event == "stop":
        # Stop runs at the end of every reply, not only when the session ends. So it blocks only
        # for work left running (a step, a run with no update), never for "no wrap-up" alone
        # (SessionEnd writes the automatic note then), and once per item: a step started in a
        # later reply still blocks, the same step never twice.
        if data.get("stop_hook_active") or (data.get("loop_count") or 0) > 0:
            return
        marker = _state_dir() / f"{_safe(key or 'none')}.stop-blocked"
        try:
            seen = set(marker.read_text(encoding="utf-8").split()) if marker.exists() else set()
        except OSError:
            seen = set()
        out = api.get(proj(slug, "/agent-sessions/current/check"), params=params) or {}
        flagged = [x for x in out.get("items") or [] if x.get("blocking")]
        blocking = [x for x in flagged if x.get("kind") != "no_wrap_up"]
        new = [x for x in blocking if f"{x.get('kind')}:{x.get('ref')}" not in seen]
        if not out.get("session") or not new:
            return
        reason = _block_reason(flagged)
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                "\n".join(sorted(seen | {f"{x.get('kind')}:{x.get('ref')}" for x in blocking})),
                encoding="utf-8",
            )
        except OSError:
            pass
        if client == "cursor":
            _emit({"followup_message": reason})
        else:
            _emit({"decision": "block", "reason": reason})
        return
    if event == "session-end":
        body: dict[str, Any] = {"note": "", "auto": True}
        if key:
            body["session"] = key
        api.post(proj(slug, "/agent-sessions/current/wrap-up"), json=body)
        try:
            (_state_dir() / f"{_safe(key or 'none')}.stop-blocked").unlink(missing_ok=True)
        except OSError:
            pass


def hook(
    event: Annotated[str, typer.Argument(help="session-start, pre-compact, stop or session-end")],
    project: ProjectOpt = None,
    client: Annotated[str, typer.Option(help="claude-code, codex or cursor")] = "claude-code",
    agent: Annotated[str | None, typer.Option(help="Agent name (default: from setup).")] = None,
) -> None:
    """Run one agent hook (reads the hook JSON on stdin). Always exits 0; prints nothing when
    Cairn cannot be reached."""
    if event not in HOOK_EVENTS:
        raise typer.Exit(0)
    try:
        run_hook(event, client, project, agent)
    except (CliError, httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        pass
    except typer.Exit:
        pass
    except Exception:  # noqa: BLE001 - a hook must never break the agent
        pass
    raise typer.Exit(0)


# --------------------------------------------------------------------------- setup helpers


def repo_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).resolve()
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=start,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return start


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        fail(f"Cannot read {path}: {e}. Fix or move it, then run the setup again.")
    return data if isinstance(data, dict) else {}


def _dump_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


def _is_cairn_hook(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    cmd = str(entry.get("command") or "")
    return cmd.startswith("cairn hook ") or " cairn hook " in f" {cmd}"


def hook_command(event: str, client: str, slug: str | None) -> str:
    parts = ["cairn", "hook", event]
    if client != "claude-code":
        parts += ["--client", client]
    if slug:
        parts += ["--project", slug]
    return " ".join(shlex.quote(p) for p in parts)


def merge_hooks(data: dict[str, Any], client: str, slug: str | None) -> dict[str, Any]:
    """Hooks of Claude Code / Codex (same format) or Cursor merged into a settings dict: our old
    entries are replaced, every other hook stays. Idempotent."""
    data = json.loads(json.dumps(data))  # a copy
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    data["hooks"] = hooks
    events = CURSOR_EVENTS if client == "cursor" else CLAUDE_EVENTS
    for name, ours in events.items():
        groups = hooks.get(name) if isinstance(hooks.get(name), list) else []
        if client == "cursor":
            kept = [g for g in groups if not _is_cairn_hook(g)]
            entry: dict[str, Any] = {"command": hook_command(ours, client, slug)}
            if ours == "stop":
                entry["loop_limit"] = 1
            kept.append(entry)
        else:
            kept = []
            for g in groups:
                if not isinstance(g, dict):
                    kept.append(g)
                    continue
                inner = [h for h in g.get("hooks") or [] if not _is_cairn_hook(h)]
                if inner:
                    kept.append({**g, "hooks": inner})
                elif not g.get("hooks"):
                    kept.append(g)
            timeout = 10
            if ours == "session-end":
                timeout = 3 if client == "codex" else 5
            kept.append(
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": hook_command(ours, client, slug),
                            "timeout": timeout,
                        }
                    ]
                }
            )
        hooks[name] = kept
    if client == "cursor":
        data.setdefault("version", 1)
    return data


def remove_hooks(data: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(json.dumps(data))
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return data
    for name in list(hooks):
        groups = hooks[name] if isinstance(hooks[name], list) else []
        kept = []
        for g in groups:
            if _is_cairn_hook(g):
                continue
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                inner = [h for h in g["hooks"] if not _is_cairn_hook(h)]
                if not inner and g["hooks"]:
                    continue
                g = {**g, "hooks": inner}
            kept.append(g)
        if kept:
            hooks[name] = kept
        else:
            del hooks[name]
    if not hooks:
        data.pop("hooks", None)
    return data


def rules_block(text: str) -> str:
    return f"{MARK_START}\n{text.strip()}\n{MARK_END}\n"


def add_rules(old: str, text: str) -> str:
    if MARK_START in old:
        return old
    if not old:
        return rules_block(text)
    sep = "" if old.endswith("\n\n") else ("\n" if old.endswith("\n") else "\n\n")
    return old + sep + rules_block(text)


def remove_rules(old: str) -> str:
    pattern = re.compile(re.escape(MARK_START) + r"[\s\S]*?" + re.escape(MARK_END) + r"\n?")
    new = pattern.sub("", old)
    if new == old:
        return old
    return new.rstrip("\n") + "\n" if new.strip() else ""


class Plan:
    """File changes of a setup or remove run: shown as a diff with --dry-run, else written."""

    def __init__(self) -> None:
        self.files: list[tuple[Path, str, str]] = []  # (path, old, new)
        self.notes: list[str] = []

    def change(self, path: Path, new: str) -> None:
        try:
            old = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            old = ""
        if old != new:
            self.files.append((path, old, new))

    def show(self) -> None:
        if not self.files:
            typer.echo("No file changes.")
        for path, old, new in self.files:
            diff = difflib.unified_diff(
                old.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=f"{path} (now)",
                tofile=f"{path} (after setup)",
            )
            typer.echo("".join(diff))

    def write(self) -> None:
        for path, _old, new in self.files:
            path.parent.mkdir(parents=True, exist_ok=True)
            if new:
                path.write_text(new, encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
            typer.echo(f"wrote {path}")


def _mcp_url(url: str) -> str:
    return f"{url}/mcp?tools=core"


def _helper_command(slug: str, name: str) -> str:
    """The headersHelper: no agent name in it, so a committed .mcp.json works for every
    teammate (each one's `cairn agent setup` notes which of their agents this project uses)."""
    del name
    return " ".join(shlex.quote(p) for p in ("cairn", "agent", "headers", "--project", slug))


def _ensure_token(
    api: Api, url: str, slug: str, name: str, client: str, dry_run: bool
) -> tuple[str | None, str]:
    """(token, what happened). Reuses a stored token that still works for this project."""
    old = stored_token(url, slug, name)  # never $CAIRN_AGENT_TOKEN: it may be another one
    if old:
        probe = Api(url, old)
        try:
            me = probe.get("/api/me") or {}
            agent = me.get("agent") or {}
            if agent.get("name", "").lower() == name.lower():
                probe.get(proj(slug))
                return old, f"kept the agent token of {name} (it still works)"
        except CliError:
            pass
    if dry_run:
        return None, f"would create a token for agent {name} (log + read, project {slug})"
    agents = call(lambda: api.get("/api/agents")) or []
    found = next((a for a in agents if str(a.get("name", "")).lower() == name.lower()), None)
    if found is None:
        out = call(
            lambda: api.post(
                "/api/agents",
                json={
                    "name": name,
                    "kind": client if client in CLIENTS else "custom",
                    "description": "Set up with `cairn agent setup`.",
                    "create_token": True,
                    "projects": [slug],
                },
            )
        )
        token = ((out or {}).get("token") or {}).get("token")
        what = f"created the agent {name} with a log token for {slug}"
    else:
        out = call(
            lambda: api.post(
                "/api/tokens",
                json={
                    "name": f"{name} ({slug}, cairn agent setup)",
                    "agent_id": found["id"],
                    "scopes": ["log", "read"],
                    "projects": [slug],
                },
            )
        )
        token = (out or {}).get("token")
        what = f"made a new log token for the agent {name} ({slug})"
    if not token:
        fail("Cairn did not return a token.")
    where = store_token(url, slug, name, token)
    return token, f"{what}; token kept in {where}"


_TOML_HEADER = re.compile(r"^\s*\[\[?\s*([^\]]*?)\s*\]\]?\s*(#.*)?$")
_CAIRN_TABLE = re.compile(r"""^mcp_servers\s*\.\s*(cairn|"cairn"|'cairn')(\s*\..*)?$""")


def _cut_cairn_tables(text: str) -> tuple[str, bool]:
    """`text` without the `[mcp_servers.cairn]` table (and its sub-tables), as text: every
    other line, comment and blank line stays as it was. (new text, found)."""
    out: list[str] = []
    inside = found = False
    for line in text.splitlines(keepends=True):
        m = _TOML_HEADER.match(line)
        if m:
            inside = bool(_CAIRN_TABLE.match(m.group(1)))
            found = found or inside
        if not inside:
            out.append(line)
    return "".join(out), found


def _cairn_entry(url: str) -> dict[str, Any]:
    # Codex sends the header X-Cairn-Window only when CAIRN_WINDOW is set (one id per Codex
    # window, see CODEX_WINDOW_LINE): then two Codex windows with one token are two sessions,
    # as the hooks (children of that Codex) send the same id
    return {
        "url": _mcp_url(url),
        "bearer_token_env_var": "CAIRN_AGENT_TOKEN",
        "env_http_headers": {"X-Cairn-Window": "CAIRN_WINDOW"},
    }


# a shell function for the profile: every Codex window gets its own window id
CODEX_WINDOW_LINE = 'codex() { CAIRN_WINDOW="cx$$-$RANDOM$RANDOM" command codex "$@"; }'


def _toml_merge_codex(path: Path, url: str) -> str:
    """~/.codex/config.toml with our `[mcp_servers.cairn]` table. Only that table changes (as
    text), so the person's comments, order and style stay."""
    import tomli_w

    try:
        old = path.read_text(encoding="utf-8")
        data = tomllib.loads(old)
    except FileNotFoundError:
        old, data = "", {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        fail(f"Cannot read {path}: {e}")
    entry = _cairn_entry(url)
    if (data.get("mcp_servers") or {}).get("cairn") == entry:
        return old
    rest, _found = _cut_cairn_tables(old)
    block = tomli_w.dumps({"mcp_servers": {"cairn": entry}})
    if rest.strip():
        rest = rest.rstrip("\n") + "\n\n"
    else:
        rest = ""
    new = rest + block
    try:
        if (tomllib.loads(new).get("mcp_servers") or {}).get("cairn") == entry:
            return new
    except tomllib.TOMLDecodeError:
        pass
    # an unusual layout (an inline `mcp_servers = {...}`, a dotted `cairn.url = ...`): rewrite
    # the whole file, as before
    servers = data.setdefault("mcp_servers", {})
    servers["cairn"] = entry
    return tomli_w.dumps(data)


def _toml_remove_codex(path: Path) -> str | None:
    import tomli_w

    try:
        old = path.read_text(encoding="utf-8")
        data = tomllib.loads(old)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    servers = data.get("mcp_servers")
    if not (isinstance(servers, dict) and "cairn" in servers):
        return None
    new, found = _cut_cairn_tables(old)
    if found:
        new = re.sub(r"\n{3,}", "\n\n", new)
        new = new.rstrip("\n") + "\n" if new.strip() else ""
        try:
            if "cairn" not in (tomllib.loads(new).get("mcp_servers") or {}):
                return new
        except tomllib.TOMLDecodeError:
            pass
    del servers["cairn"]
    if not servers:
        del data["mcp_servers"]
    return tomli_w.dumps(data)


def _claude_cli() -> str | None:
    if os.environ.get("CAIRN_NO_CLAUDE_CLI"):
        return None
    return shutil.which("claude")


# --------------------------------------------------------------------------- setup / remove


@agent_app.command("setup")
def setup(
    client: Annotated[str, typer.Option(help="claude-code, codex or cursor")] = "claude-code",
    project: ProjectOpt = None,
    scope: Annotated[
        str, typer.Option(help="repo: hooks and MCP entry in this repo; user: for all your repos")
    ] = "repo",
    name: Annotated[str | None, typer.Option(help="Agent name (default: the client name).")] = None,
    repo: Annotated[
        Path | None, typer.Option(help="The repo (default: the git repo here).")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show the changes; write nothing.")
    ] = False,
    no_rules: Annotated[
        bool, typer.Option("--no-rules", help="Do not add the agent rules.")
    ] = False,
) -> None:
    """Connect an agent to a Cairn project: token, MCP server (?tools=core), hooks, rules."""
    if client not in CLIENTS:
        fail(f"--client must be one of: {', '.join(CLIENTS)}")
    if scope not in ("repo", "user"):
        fail("--scope must be repo or user")
    url, slug, cfg = _url_and_slug(project)
    person_token = os.environ.get("CAIRN_TOKEN") or cfg.get("token")
    if not person_token:
        fail("Not logged in. Run: cairn login --url URL (with your personal token).")
    api = Api(url, person_token)
    me = call(lambda: api.get("/api/me")) or {}
    if not me.get("user"):
        fail("Your login token was not accepted. Run: cairn login --url URL")
    if me.get("agent"):
        fail(
            "You are logged in with an agent token. Log in with your personal token "
            "(cairn login --url URL) to set up an agent; the agent gets its own token."
        )
    call(lambda: api.get(proj(slug)))
    agent = name or client
    root = (repo or repo_root()).resolve()
    home = Path.home()
    plan = Plan()

    token, token_note = _ensure_token(api, url, slug, agent, client, dry_run)
    plan.notes.append(token_note)

    # (2) the MCP server, with ?tools=core
    hook_slug: str | None = slug
    if client == "claude-code":
        entry = {
            "type": "http",
            "url": _mcp_url(url),
            "headersHelper": _helper_command(slug, agent),
        }
        if scope == "repo":
            path = root / ".mcp.json"
            data = _read_json(path)
            servers = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else {}
            data["mcpServers"] = {**servers, "cairn": entry}
            plan.change(path, _dump_json(data))
            plan.notes.append(
                "MCP: .mcp.json has the cairn server; its token comes from `cairn agent headers` "
                "(no token in the file). Claude Code asks once to trust the project servers."
            )
        else:
            hook_slug = None
            cmd = ["claude", "mcp", "add-json", "--scope", "user", "cairn", json.dumps(entry)]
            plan.notes.append("MCP: " + " ".join(shlex.quote(c) for c in cmd))
            exe = _claude_cli()
            if exe and not dry_run:
                subprocess.run(
                    [exe, "mcp", "remove", "--scope", "user", "cairn"],
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                done = subprocess.run(
                    [exe, *cmd[1:]], capture_output=True, text=True, timeout=30, check=False
                )
                if done.returncode != 0:
                    plan.notes.append(f"`claude mcp add-json` failed: {done.stderr.strip()[:300]}")
            elif not exe:
                plan.notes.append(
                    "The `claude` command is not on PATH: run the line above yourself."
                )
        settings = (
            (root / ".claude" / "settings.json")
            if scope == "repo"
            else (home / ".claude" / "settings.json")
        )
        plan.change(settings, _dump_json(merge_hooks(_read_json(settings), client, hook_slug)))
        rules_file = root / "CLAUDE.md"
    elif client == "codex":
        path = home / ".codex" / "config.toml"
        plan.change(path, _toml_merge_codex(path, url))
        hooks_path = (
            (root / ".codex" / "hooks.json")
            if scope == "repo"
            else (home / ".codex" / "hooks.json")
        )
        if scope == "user":
            hook_slug = None
        plan.change(hooks_path, _dump_json(merge_hooks(_read_json(hooks_path), client, hook_slug)))
        rules_file = root / "AGENTS.md"
        plan.notes.append(
            "Codex reads the token from CAIRN_AGENT_TOKEN. Add this line to your shell profile "
            f'(it has no token in it): export CAIRN_AGENT_TOKEN="$(cairn agent headers --raw --project {slug} --agent {agent})"'
        )
        plan.notes.append(
            "Two Codex windows with one token: to keep their work on two session cards, give "
            f"each window its own id. Add this line to your shell profile too: {CODEX_WINDOW_LINE}"
        )
    else:  # cursor
        mcp_path = (
            (root / ".cursor" / "mcp.json") if scope == "repo" else (home / ".cursor" / "mcp.json")
        )
        data = _read_json(mcp_path)
        servers = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else {}
        data["mcpServers"] = {
            **servers,
            "cairn": {
                "url": _mcp_url(url),
                "headers": {"Authorization": "Bearer ${env:CAIRN_AGENT_TOKEN}"},
            },
        }
        plan.change(mcp_path, _dump_json(data))
        hooks_path = (
            (root / ".cursor" / "hooks.json")
            if scope == "repo"
            else (home / ".cursor" / "hooks.json")
        )
        if scope == "user":
            hook_slug = None
        plan.change(hooks_path, _dump_json(merge_hooks(_read_json(hooks_path), client, hook_slug)))
        rules_file = root / "AGENTS.md"
        plan.notes.append(
            "Cursor reads the token from CAIRN_AGENT_TOKEN. Add this line to your shell profile "
            f'(it has no token in it): export CAIRN_AGENT_TOKEN="$(cairn agent headers --raw --project {slug} --agent {agent})"'
        )
        plan.notes.append(
            "Cursor sends no window id: two Cursor chats that use Cairn at the same time share "
            "one session card for their MCP calls (Cairn adds a session_warning to the answers)."
        )

    # (4) the agent rules, between markers
    if not no_rules and scope == "repo":
        info = call(lambda: api.get("/api/agents/connect-info", params={"project": slug})) or {}
        text = info.get("instructions") or ""
        if text:
            try:
                old = rules_file.read_text(encoding="utf-8")
            except FileNotFoundError:
                old = ""
            plan.change(rules_file, add_rules(old, text))

    # remember which agent this project uses (hooks and `cairn agent headers` read it)
    if not dry_run:
        cfg = load_config()
        agents_cfg = dict(_agents_cfg(cfg))
        agents_cfg[slug] = {"name": agent, "client": client}
        cfg["agents"] = agents_cfg
        save_config(cfg)

    if dry_run:
        typer.echo("Dry run: nothing is written.\n")
        plan.show()
    else:
        plan.write()
    for note in plan.notes:
        typer.echo(f"- {note}")

    # (5) check: who am I with the agent token, and does the MCP server answer
    if token and not dry_run:
        probe = Api(url, token)
        try:
            me = probe.get("/api/me") or {}
            who = (me.get("agent") or {}).get("name")
            typer.echo(
                f"- whoami: {who} (for {(me.get('user') or {}).get('name')}), scopes {', '.join(me.get('scopes') or [])}"
            )
        except CliError as e:
            typer.secho(f"- whoami failed: {e}", fg=typer.colors.YELLOW)
        try:
            r = probe.client.post(
                "/mcp?tools=core",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "ping", "arguments": {}},
                },
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
            )
            ok = r.status_code == 200 and "error" not in (r.json() or {})
            typer.echo("- MCP ping: ok" if ok else f"- MCP ping: HTTP {r.status_code}")
        except Exception as e:  # noqa: BLE001 - a failed ping is a warning, not a failed setup
            typer.secho(f"- MCP ping failed: {e}", fg=typer.colors.YELLOW)
        typer.echo("Done. Start your agent in this repo: the first turn has the Cairn briefing.")


@agent_app.command("remove")
def remove(
    client: Annotated[str, typer.Option(help="claude-code, codex or cursor")] = "claude-code",
    scope: Annotated[str, typer.Option(help="repo or user")] = "repo",
    repo: Annotated[
        Path | None, typer.Option(help="The repo (default: the git repo here).")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show the changes; write nothing.")
    ] = False,
) -> None:
    """Undo `cairn agent setup`: hooks, the MCP entry and the rules block (by marker). The
    token stays; revoke it on the Agents & tokens page if you no longer need it."""
    if client not in CLIENTS:
        fail(f"--client must be one of: {', '.join(CLIENTS)}")
    root = (repo or repo_root()).resolve()
    home = Path.home()
    plan = Plan()
    if client == "claude-code":
        settings = (
            (root / ".claude" / "settings.json")
            if scope == "repo"
            else (home / ".claude" / "settings.json")
        )
        if settings.exists():
            plan.change(settings, _dump_json(remove_hooks(_read_json(settings))))
        if scope == "repo":
            path = root / ".mcp.json"
            if path.exists():
                data = _read_json(path)
                servers = data.get("mcpServers")
                if isinstance(servers, dict) and "cairn" in servers:
                    del servers["cairn"]
                    plan.change(path, _dump_json(data) if (servers or len(data) > 1) else "")
        else:
            exe = _claude_cli()
            if exe and not dry_run:
                subprocess.run(
                    [exe, "mcp", "remove", "--scope", "user", "cairn"],
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
            plan.notes.append("MCP: claude mcp remove --scope user cairn")
        rules_file = root / "CLAUDE.md"
    else:
        hooks_dir = ".codex" if client == "codex" else ".cursor"
        hooks_path = (
            (root / hooks_dir / "hooks.json")
            if scope == "repo"
            else (home / hooks_dir / "hooks.json")
        )
        if hooks_path.exists():
            plan.change(hooks_path, _dump_json(remove_hooks(_read_json(hooks_path))))
        if client == "codex":
            path = home / ".codex" / "config.toml"
            new = _toml_remove_codex(path)
            if new is not None:
                plan.change(path, new)
        else:
            mcp_path = (
                (root / ".cursor" / "mcp.json")
                if scope == "repo"
                else (home / ".cursor" / "mcp.json")
            )
            if mcp_path.exists():
                data = _read_json(mcp_path)
                servers = data.get("mcpServers")
                if isinstance(servers, dict) and "cairn" in servers:
                    del servers["cairn"]
                    plan.change(mcp_path, _dump_json(data))
        rules_file = root / "AGENTS.md"
    if scope == "repo" and rules_file.exists():
        plan.change(rules_file, remove_rules(rules_file.read_text(encoding="utf-8")))
    if dry_run:
        typer.echo("Dry run: nothing is written.\n")
        plan.show()
    else:
        plan.write()
    for note in plan.notes:
        typer.echo(f"- {note}")


@agent_app.command("headers")
def headers(
    project: ProjectOpt = None,
    agent: Annotated[str | None, typer.Option(help="Agent name (default: from setup).")] = None,
    raw: Annotated[bool, typer.Option("--raw", help="Print only the token.")] = False,
) -> None:
    """Print the MCP auth header of this project's agent as JSON (Claude Code `headersHelper`),
    or only the token with --raw (for CAIRN_AGENT_TOKEN in Codex / Cursor)."""
    url, slug, cfg = _url_and_slug(project)
    name = agent_name_for(cfg, slug, agent)
    token = load_token(url, slug, name) if name else None
    if not token:
        hint = ""
        if name and token_file(slug, name).exists():  # an older file, with no server address
            hint = " (the kept token file is from an older setup and names no server)"
        typer.echo(
            f"No agent token for {slug} on {url}{hint}. Run: cairn agent setup --project {slug}",
            err=True,
        )
        raise typer.Exit(1)
    if raw:
        typer.echo(token)
        return
    out = {"Authorization": f"Bearer {token}"}
    # which window this is: the SessionStart hook of the same window sends the same id with
    # its briefing, so this window's MCP calls join its own session (not another window's)
    win = window_id()
    if win:
        out["X-Cairn-Window"] = win
    key = os.environ.get("CAIRN_SESSION")
    if key and re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", key):
        out["X-Cairn-Session"] = key
    typer.echo(json.dumps(out))
