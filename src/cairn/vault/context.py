"""Per-project lookups used while files are written or read (module S).

People are written by **handle** (`lena`); an agent's work is `by: lena` + `via: claude-code`
(SPEC-V2 S.5.2; one-value fields such as `assignee` write `claude-code (for lena)`).
References to other entities are Obsidian wikilinks to their file name (`"[[0003-bad-tiles|#3]]"`
for numbered items, `"[[era5-global-surface]]"` for the others), or the v1 form
`"[[pointer:01ABC]]"` for things without a file of their own.

Serializers of every module may use the public helpers:

    from cairn.vault.context import person, parse_person, ref_link, parse_ref

    fm["owner"] = person(db, obj.project_id, obj.owner_user_id)          # "lena" | None
    user_id, agent_id = parse_person(db, project.id, fm.get("owner"))
    fm["paper"] = ref_link(db, obj.project_id, "doc", obj.paper_doc_id)  # "[[paper-draft]]"
    ref = parse_ref(db, project.id, fm.get("paper"))                     # ("doc", id) | None

The cache lives in `db.info` and is dropped when the transaction ends.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.enums import ENTITY_TYPES
from cairn.vault.fmt import slugify

_CACHE_KEY = "cairn_vault_ctx"
PEOPLE_SETTING = "vault_people"  # Project.settings key: {user_id: handle} for non-members

_AGENT = re.compile(r"^(?P<agent>.+?) \(for (?P<user>[^()]+)\)$")
WIKI = re.compile(r"^\s*\[\[([^\[\]|]+?)(?:\|([^\[\]]*))?\]\](.*)$", re.DOTALL)


@dataclass
class ProjectCtx:
    project_id: str
    handles: dict[str, str] = field(default_factory=dict)  # user_id -> handle
    users: dict[str, str] = field(default_factory=dict)  # handle (lower) -> user_id
    names: dict[str, str] = field(default_factory=dict)  # user name (lower) -> user_id
    people_loaded: bool = False
    agents: dict[str, dict[str, str]] = field(default_factory=dict)  # user_id -> {name: agent_id}
    agent_names: dict[str, tuple[str, str]] = field(default_factory=dict)  # agent_id -> (name, uid)
    # files
    files_loaded: bool = False
    by_ref: dict[tuple[str, str], str] = field(default_factory=dict)  # (type, id) -> path
    by_path: dict[str, tuple[str | None, str | None]] = field(default_factory=dict)
    by_name: dict[str, list[str]] = field(default_factory=dict)  # basename (lower) -> [paths]
    # set when a non-member got a handle: project.md must be written again
    people_changed: bool = False
    # VaultFile rows by path (loaded once per transaction)
    vf_rows: dict[str, Any] | None = None
    # big batches (export): links / reactions / attachments of the project, loaded at once
    pre_links: dict[tuple[str, str], list[Any]] | None = None
    pre_reactions: dict[tuple[str, str], list[Any]] | None = None
    pre_atts: dict[tuple[str, str], list[Any]] | None = None


def ctx(db: Session, project_id: str) -> ProjectCtx:
    store: dict[str, ProjectCtx] = db.info.setdefault(_CACHE_KEY, {})
    c = store.get(project_id)
    if c is None:
        c = store[project_id] = ProjectCtx(project_id)
    return c


def drop_cache(db: Session) -> None:
    db.info.pop(_CACHE_KEY, None)


# --------------------------------------------------------------------------- people


def _base_handle(name: str, email: str = "") -> str:
    first = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    h = slugify(first, 30, "") or slugify(email.split("@")[0], 30, "") or "person"
    return h


def _load_people(db: Session, c: ProjectCtx) -> None:
    from cairn.models.core import Membership, Project, User

    if c.people_loaded:
        return
    c.people_loaded = True
    rows = list(
        db.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.project_id == c.project_id)
            .order_by(Membership.created_at, Membership.id)
        )
    )
    taken: set[str] = set()
    for m, _u in rows:
        if m.handle:
            h = m.handle.strip()
            if h.lower() in taken:  # duplicate handle in the DB: rename the later one
                m.handle = None
            else:
                taken.add(h.lower())
    for m, u in rows:
        if not m.handle:
            m.handle = _unique(_base_handle(u.name, u.email), taken)
            taken.add(m.handle.lower())
        c.handles[u.id] = m.handle
        c.users[m.handle.lower()] = u.id
        c.names.setdefault((u.name or "").strip().lower(), u.id)
    project = db.get(Project, c.project_id)
    extra = dict((project.settings or {}).get(PEOPLE_SETTING) or {}) if project else {}
    for uid, h in sorted(extra.items()):
        if uid in c.handles:
            continue
        h = str(h)
        if h.lower() in taken:
            continue
        taken.add(h.lower())
        c.handles[uid] = h
        c.users[h.lower()] = uid
    for uid, name in db.execute(select(User.id, User.name).where(User.id.in_(list(extra)))):
        c.names.setdefault((name or "").strip().lower(), uid)


def _unique(base: str, taken: set[str]) -> str:
    h, n = base, 2
    while h.lower() in taken:
        h = f"{base}{n}"
        n += 1
    return h


def handle_of(db: Session, project_id: str, user_id: str | None) -> str | None:
    """The handle of a user in a project. Users that are not members get one too (kept in
    Project.settings["vault_people"] and written to project.md `people:`)."""
    if not user_id:
        return None
    c = ctx(db, project_id)
    _load_people(db, c)
    h = c.handles.get(user_id)
    if h is not None:
        return h
    from cairn.models.core import Project, User

    user = db.get(User, user_id)
    if user is None:
        return None
    h = _unique(_base_handle(user.name, user.email), set(c.users))
    c.handles[user_id] = h
    c.users[h.lower()] = user_id
    c.names.setdefault((user.name or "").strip().lower(), user_id)
    project = db.get(Project, project_id)
    if project is not None:
        settings = dict(project.settings or {})
        people = dict(settings.get(PEOPLE_SETTING) or {})
        people[user_id] = h
        settings[PEOPLE_SETTING] = people
        project.settings = settings
    c.people_changed = True
    return h


def _agent_label(db: Session, c: ProjectCtx, agent_id: str) -> tuple[str, str] | None:
    from cairn.models.core import Agent

    hit = c.agent_names.get(agent_id)
    if hit is not None:
        return hit
    agent = db.get(Agent, agent_id)
    if agent is None:
        return None
    same = list(
        db.scalars(
            select(Agent.id).where(
                Agent.owner_user_id == agent.owner_user_id, Agent.name == agent.name
            )
        )
    )
    name = agent.name if len(same) <= 1 else f"{agent.name}#{agent.id[-6:]}"
    c.agent_names[agent_id] = (name, agent.owner_user_id)
    return c.agent_names[agent_id]


def person(db: Session, project_id: str, user_id: str | None, agent_id: str | None = None) -> Any:
    """ "lena", "claude-code (for lena)", or None."""
    c = ctx(db, project_id)
    if agent_id:
        label = _agent_label(db, c, agent_id)
        if label is not None:
            owner = handle_of(db, project_id, user_id or label[1]) or "unknown"
            return f"{label[0]} (for {owner})"
    return handle_of(db, project_id, user_id)


def by_via(
    db: Session, project_id: str, user_id: str | None, agent_id: str | None = None
) -> tuple[str | None, str | None]:
    """("lena", None) for a person, ("lena", "claude-code") for an agent working for lena
    (SPEC-V2 S.5.2: `by: lena`, `via: claude-code`)."""
    c = ctx(db, project_id)
    if agent_id:
        label = _agent_label(db, c, agent_id)
        if label is not None:
            return handle_of(db, project_id, user_id or label[1]) or "unknown", label[0]
    return handle_of(db, project_id, user_id), None


def parse_by_via(db: Session, project_id: str, by: Any, via: Any) -> tuple[str | None, str | None]:
    """Inverse of by_via: (user_id, agent_id). `by` may also be the older "agent (for lena)"."""
    if via not in (None, "") and by not in (None, ""):
        uid, _aid = parse_person(db, project_id, by)
        if uid is None:
            return None, None
        c = ctx(db, project_id)
        _load_people(db, c)
        return uid, _find_agent(db, c, uid, str(via).strip())
    return parse_person(db, project_id, by)


def parse_person(db: Session, project_id: str, text: Any) -> tuple[str | None, str | None]:
    """(user_id, agent_id) for a handle, "agent (for handle)", or a member's full name.
    Unknown people give (None, None)."""
    if text is None or text == "":
        return None, None
    s = str(text).strip()
    if s.startswith("[[") and s.endswith("]]"):
        s = s[2:-2].split("|")[0].strip()
    c = ctx(db, project_id)
    _load_people(db, c)
    m = _AGENT.match(s)
    if m:
        uid, _ = parse_person(db, project_id, m.group("user"))
        if uid is None:
            return None, None
        return uid, _find_agent(db, c, uid, m.group("agent").strip())
    key = s.lstrip("@").lower()
    uid = c.users.get(key) or c.names.get(key)
    return (uid, None) if uid else (None, None)


def _find_agent(db: Session, c: ProjectCtx, user_id: str, name: str) -> str | None:
    from cairn.models.core import Agent

    agents = c.agents.get(user_id)
    if agents is None:
        agents = {}
        for a in db.scalars(
            select(Agent).where(Agent.owner_user_id == user_id).order_by(Agent.created_at, Agent.id)
        ):
            agents.setdefault(a.name, a.id)
            agents[f"{a.name}#{a.id[-6:]}"] = a.id
        c.agents[user_id] = agents
    return agents.get(name)


def known_person(db: Session, project_id: str, text: Any) -> bool:
    return parse_person(db, project_id, text)[0] is not None


# --------------------------------------------------------------------------- files and refs


def _load_files(db: Session, c: ProjectCtx) -> None:
    from cairn.models.vault import VaultFile

    if c.files_loaded:
        return
    c.files_loaded = True
    for path, et, eid in db.execute(
        select(VaultFile.path, VaultFile.entity_type, VaultFile.entity_id).where(
            VaultFile.project_id == c.project_id
        )
    ):
        _remember(c, path, et, eid)


def _remember(c: ProjectCtx, path: str, et: str | None, eid: str | None) -> None:
    old = c.by_path.get(path)
    if old and old[0] and old[1] and c.by_ref.get((old[0], old[1])) == path:
        c.by_ref.pop((old[0], old[1]), None)
    c.by_path[path] = (et, eid)
    if et and eid and not path.endswith(".canvas"):
        c.by_ref[(et, eid)] = path
    if path.startswith("comments/") or not path.endswith(".md"):
        return  # comment files share their item's name; only .md notes are link targets
    name = stem(path).lower()
    lst = c.by_name.setdefault(name, [])
    if path not in lst:
        lst.append(path)


def vf_row(db: Session, project_id: str, path: str) -> Any:
    """The VaultFile row of a path (None when there is none). One query per transaction."""
    from cairn.models.vault import VaultFile

    c = ctx(db, project_id)
    if c.vf_rows is None:
        c.vf_rows = {
            v.path: v
            for v in db.scalars(select(VaultFile).where(VaultFile.project_id == project_id))
        }
    row = c.vf_rows.get(path)
    if row is not None and row not in db:
        c.vf_rows = None  # the row was deleted or expunged: reload
        return vf_row(db, project_id, path)
    return row


def put_vf_row(db: Session, project_id: str, row: Any) -> None:
    c = ctx(db, project_id)
    if c.vf_rows is None:
        vf_row(db, project_id, row.path)
    assert c.vf_rows is not None
    c.vf_rows[row.path] = row


def drop_vf_row(db: Session, project_id: str, path: str) -> None:
    c = ctx(db, project_id)
    if c.vf_rows is not None:
        c.vf_rows.pop(path, None)


def prefetch(db: Session, project_id: str) -> None:
    """Load the links, reactions and attachments of a project at once (big exports)."""
    from cairn.models.core import Attachment, Link, Reaction

    c = ctx(db, project_id)
    c.pre_links, c.pre_reactions, c.pre_atts = {}, {}, {}
    for link in db.scalars(select(Link).where(Link.project_id == project_id)):
        c.pre_links.setdefault((link.src_type, link.src_id), []).append(link)
    for r in db.scalars(select(Reaction).where(Reaction.project_id == project_id)):
        c.pre_reactions.setdefault((r.target_type, r.target_id), []).append(r)
    for a in db.scalars(
        select(Attachment)
        .where(Attachment.project_id == project_id)
        .order_by(Attachment.created_at, Attachment.id)
    ):
        c.pre_atts.setdefault((a.target_type, a.target_id), []).append(a)


def end_prefetch(db: Session, project_id: str) -> None:
    c = ctx(db, project_id)
    c.pre_links = c.pre_reactions = c.pre_atts = None


def prefetched(db: Session, project_id: str, what: str) -> dict[tuple[str, str], list[Any]] | None:
    store = db.info.get(_CACHE_KEY) or {}
    c = store.get(project_id)
    return getattr(c, f"pre_{what}") if c is not None else None


# file names (stems, lower case) that were files of a project and are gone (renamed or deleted)
# in this process: a link to such a name is stale, not a link a person typed for later
_FORMER: dict[str, set[str]] = {}


def former_name(project_id: str, name: str) -> bool:
    return stem(name).lower() in _FORMER.get(project_id, set())


def forget_path(db: Session, project_id: str, path: str) -> None:
    if path.endswith(".md") and not path.startswith("comments/"):
        _FORMER.setdefault(project_id, set()).add(stem(path).lower())
    c = ctx(db, project_id)
    _load_files(db, c)
    old = c.by_path.pop(path, None)
    if old and old[0] and old[1] and c.by_ref.get((old[0], old[1])) == path:
        c.by_ref.pop((old[0], old[1]), None)
    lst = c.by_name.get(stem(path).lower())
    if lst and path in lst:
        lst.remove(path)


def remember_path(db: Session, project_id: str, path: str, et: str | None, eid: str | None) -> None:
    c = ctx(db, project_id)
    _load_files(db, c)
    _remember(c, path, et, eid)


def stem(path: str) -> str:
    """File name without folder and extension: "issues/0001-x.md" -> "0001-x"."""
    p = PurePosixPath(path)
    return p.name[: -len(p.suffix)] if p.suffix else p.name


def path_of(db: Session, project_id: str, entity_type: str, entity_id: str) -> str | None:
    c = ctx(db, project_id)
    _load_files(db, c)
    return c.by_ref.get((entity_type, entity_id))


def ref_of_path(db: Session, project_id: str, path: str) -> tuple[str | None, str | None] | None:
    c = ctx(db, project_id)
    _load_files(db, c)
    return c.by_path.get(path)


def name_taken(db: Session, project_id: str, path: str) -> bool:
    """True when another file of the project has the same file name (Obsidian needs unique names)."""
    c = ctx(db, project_id)
    _load_files(db, c)
    return any(p != path for p in c.by_name.get(stem(path).lower(), []))


# numbered types get a short label in the links Cairn writes: [[0012-ps-bias-in-era5|#12]]
_NUMBERED_LABEL = re.compile(r"^(\d{1,6})-")


def link_label(entity_type: str, path: str) -> str | None:
    """The label Cairn writes in a link to this file (SPEC-V2 S.5.3, D12): "#12" for numbered
    items (issues, tasks, ideas, decisions, discussions), none for the others (their file name
    already reads well)."""
    if entity_type not in ("issue", "task", "idea", "decision", "thread"):
        return None
    m = _NUMBERED_LABEL.match(stem(path))
    return f"#{int(m.group(1))}" if m else None


def ref_link(db: Session, project_id: str, entity_type: str | None, entity_id: str | None) -> Any:
    """A wikilink string for a ref: "[[file-name]]" (or "[[0012-name|#12]]" for numbered items)
    when it has a file, else "[[type:id]]"."""
    if not entity_type or not entity_id:
        return None
    path = path_of(db, project_id, entity_type, entity_id)
    if path is not None:
        c = ctx(db, project_id)
        name = stem(path)
        if len(c.by_name.get(name.lower(), [])) > 1 or not path.endswith(".md"):
            # not unique: use the path form, which Obsidian also understands
            name = path[:-3] if path.endswith(".md") else path
        label = link_label(entity_type, path) if path.endswith(".md") else None
        return f"[[{name}|{label}]]" if label else f"[[{name}]]"
    if entity_type in NO_FILE_TYPES:
        # these never get a file of their own: a plain "type:key" (Cairn reads it; in Obsidian a
        # wikilink to it would make an empty note)
        return f"{entity_type}:{entity_id}"
    return f"[[{entity_type}:{entity_id}]]"


# things that live inside another file or outside the folder (GitHub issues)
NO_FILE_TYPES = ("github_issue", "pointer", "post", "note", "comment")


def split_link(text: Any) -> tuple[str, str]:
    """("target inside [[ ]]" or the plain text, the rest after "]]")."""
    s = "" if text is None else str(text)
    m = WIKI.match(s)
    if m is None:
        return s.strip(), ""
    return m.group(1).strip(), m.group(3)


def parse_ref(
    db: Session, project_id: str, text: Any, expected: str | tuple[str, ...] | None = None
) -> tuple[str, str] | None:
    """Resolve "[[file-name]]", "[[folder/file-name]]", "[[type:key]]" (v1 form, also
    "[[issue:12]]") or a bare file name / id to (type, id). None when it cannot be resolved."""
    if text is None or text == "":
        return None
    target, _rest = split_link(text)
    if not target:
        return None
    exp = (expected,) if isinstance(expected, str) else expected
    c = ctx(db, project_id)
    _load_files(db, c)
    typed = re.match(r"^([a-z_]+):(.+)$", target)
    if typed:
        from cairn.wikilinks import normalize_type

        et = normalize_type(typed.group(1))
        if et is not None and et in ENTITY_TYPES:
            key = typed.group(2).strip()
            row_id = _resolve_key(db, project_id, et, key)
            if row_id is not None and (exp is None or et in exp):
                return et, row_id
            return None
    # a path or a file name
    cand = target if target in c.by_path or target.endswith(".md") else target + ".md"
    hit = c.by_path.get(cand)
    if hit is None:
        paths = c.by_name.get(stem(cand).lower(), [])
        for p in sorted(paths):
            if c.by_path.get(p, (None, None))[0]:
                hit = c.by_path[p]
                break
    if hit and hit[0] and hit[1] and (exp is None or hit[0] in exp):
        return hit[0], hit[1]
    if exp and len(exp) == 1:
        rid = _resolve_key(db, project_id, exp[0], target)
        if rid is not None:
            return exp[0], rid
    return None


def _resolve_key(db: Session, project_id: str, et: str, key: str) -> str | None:
    """The id of (type, key) where key is an id, number or slug. Things without a lookup (and
    not found) keep the key as id, so links to non-file things (pointers ...) survive."""
    from cairn.entities import REGISTRY, get_entity

    kind = REGISTRY.get(et)
    if kind is None:
        return None
    try:
        row = get_entity(db, project_id, et, key)
    except Exception:  # noqa: BLE001 - a bad key is just "not found"
        row = None
    if row is not None:
        return key if kind.lookup is not None and et in ("github_issue", "repo", "file") else row.id
    if et in ("github_issue", "repo", "file", "pointer", "post", "note", "comment"):
        return key
    pending = db.info.get("cairn_vault_pending_ids") or set()
    if (et, key) in pending:
        return key
    return None
