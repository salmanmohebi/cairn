"""Module C (docs): pydantic schemas for docs, versions, meetings and comments."""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, Field, field_validator

from cairn.enums import DocKind, EntityType
from cairn.schemas.core import ActorOut, ClientKey, EntityInfoOut, EntityOut, ORMModel

# --------------------------------------------------------------------------- docs


def clean_title(v: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError("Please give a title")
    if "[" in v or "]" in v or "|" in v:
        raise ValueError("A title cannot contain [ ] or |")
    return v


class DocIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    slug: str | None = Field(None, max_length=200)
    kind: DocKind = "note"
    body: str = ""
    message: str = Field("", max_length=300)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return clean_title(v)


class DocUpdate(BaseModel):
    """PUT body. `base_version` is the version you started editing from."""

    base_version: int = Field(ge=1)
    body: str | None = None
    title: str | None = Field(None, min_length=1, max_length=300)
    kind: DocKind | None = None
    message: str = Field("", max_length=300)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        return None if v is None else clean_title(v)


class DocAppend(BaseModel):
    """Append Markdown to the end of a doc (no base_version needed; used by agents)."""

    text: str = Field(min_length=1)
    heading: str | None = Field(None, max_length=200)
    message: str = Field("", max_length=300)


class DocListItem(EntityOut):
    title: str
    slug: str
    kind: str
    version: int
    excerpt: str = ""
    words: int = 0
    open_comments: int = 0
    last_edited_by: ActorOut | None = None


class DocOut(DocListItem):
    body: str
    url: str = ""


class DocVersionOut(ORMModel):
    id: str
    doc_id: str
    version: int
    title: str
    kind: str
    message: str
    created_at: dt.datetime
    author: ActorOut
    words: int = 0


class DocVersionDetail(DocVersionOut):
    body: str


class DocConflict(BaseModel):
    """Body of the 409 answer to a PUT with an old base_version."""

    detail: str
    current: DocOut
    base: DocVersionDetail | None = None


class BacklinkOut(EntityInfoOut):
    link_id: str
    auto: bool = False  # created from a wikilink (not added by hand)


class WikiTargetOut(BaseModel):
    raw: str
    type: str
    key: str
    label: str | None = None
    resolved: EntityInfoOut | None = None


class BacklinksOut(BaseModel):
    backlinks: list[BacklinkOut]  # entities whose text mentions this doc
    outgoing: list[WikiTargetOut]  # wikilinks in this doc (resolved or not)


# --------------------------------------------------------------------------- meetings


class MeetingIn(BaseModel):
    date: dt.date | None = None  # default: today, or the date found in `raw`
    title: str = Field("", max_length=300)
    attendees: list[str] | None = None
    notes: str | None = None
    raw: str = ""
    from_template: bool = False  # fill empty notes with the meeting template
    client_key: ClientKey = None
    # M8: the meeting this one follows up (id, or "last" = the newest meeting with the same
    # title). Its open tasks and what each attendee did since go into the new notes.
    follow_up_of: str | None = Field(None, max_length=300)


class MeetingPatch(BaseModel):
    date: dt.date | None = None
    title: str | None = Field(None, max_length=300)
    attendees: list[str] | None = None
    notes: str | None = None
    raw: str | None = None


class ExtractedItemOut(BaseModel):
    type: str  # task | decision
    id: str
    number: int
    title: str
    status: str
    url: str
    owner_guess: str | None = None
    assignee: dict[str, str] | None = None  # {id, name} when the owner matched one member


class MeetingRef(BaseModel):
    """A short reference to a meeting (follow-up chains)."""

    id: str
    title: str
    date: dt.date
    url: str = ""


class MeetingListItem(EntityOut):
    date: dt.date
    title: str
    attendees: list[str]
    task_count: int = 0
    decision_count: int = 0
    has_raw: bool = False
    client_key: str | None = None
    follow_up_of_id: str | None = None


class MeetingOut(MeetingListItem):
    notes: str
    raw: str
    url: str = ""
    tasks: list[ExtractedItemOut] = []
    decisions: list[ExtractedItemOut] = []
    # M8: the meeting this one follows up, and the newest meeting that follows up this one
    follow_up_of: MeetingRef | None = None
    next_meeting: MeetingRef | None = None


class FollowUpOut(BaseModel):
    """M8: what a follow-up of `previous` starts with (also a preview before creating it)."""

    previous: MeetingRef | None = None
    attendees: list[str] = []
    notes: str = ""  # "Open from last time" + "Since last time" (Markdown, plain wikilinks)
    open_tasks: list[ExtractedItemOut] = []


class ParsedItemOut(BaseModel):
    type: str  # task | decision
    title: str
    line: str
    owner_guess: str | None = None
    assignee: dict[str, str] | None = None
    due_date: dt.date | None = None
    done: bool = False
    exists: bool = False  # already extracted earlier (will be skipped)


class ExtractOut(BaseModel):
    dry_run: bool
    items: list[ParsedItemOut]
    created: list[ExtractedItemOut]
    skipped: int


# --------------------------------------------------------------------------- comments


class Anchor(BaseModel):
    quote: str = Field(min_length=1, max_length=2000)
    prefix: str = Field("", max_length=200)
    suffix: str = Field("", max_length=200)


class CommentIn(BaseModel):
    target_type: EntityType
    target_id: str = Field(min_length=1)
    body: str = Field(min_length=1, max_length=20000)
    parent_id: str | None = None
    anchor: Anchor | None = None
    client_key: ClientKey = None

    @field_validator("body")
    @classmethod
    def _body(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("A comment cannot be empty")
        return v


class CommentPatch(BaseModel):
    body: str = Field(min_length=1, max_length=20000)


class CommentOut(EntityOut):
    target_type: str
    target_id: str
    parent_id: str | None
    anchor: dict[str, Any] | None
    body: str
    resolved: bool
    resolved_at: dt.datetime | None = None
    edited_at: dt.datetime | None = None
    reply_count: int = 0
    client_key: str | None = None


class CommentCountsOut(BaseModel):
    target_type: str
    counts: dict[str, int]  # target_id -> number of comments (all, including replies)
    open: dict[str, int]  # target_id -> unresolved threads
