"""Response shapes of the Connections API (api/connections.py). See cairn.connections."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Family = Literal["data", "work", "claim", "think", "problem", "source", "other"]
Ring = Literal["checked", "draft", "dead", "suspect", "none"]
Side = Literal["up", "down", "top", "bottom", "center"]
Mode = Literal["up", "down", "for_against", "nearby"]
Stance = Literal["supports", "opposes", "informs"]
EdgeStyle = Literal["lineage", "evidence", "problem", "loose"]


class ClusterOut(BaseModel):
    count: int
    rel: str
    by_status: dict[str, int]
    best: str | None = None
    members: list[ConnNode] = []


class ConnNode(BaseModel):
    ref: str  # "type:key"; a cluster is "cluster:<n>"
    type: str
    key: str
    title: str
    family: Family
    status: str | None = None
    ring: Ring = "none"
    suspect_reason: str | None = None
    url: str = ""
    distance: int = 0
    side: Side = "center"
    cluster: ClusterOut | None = None
    owner: str | None = None
    updated_at: str | None = None


class EdgeAgent(BaseModel):
    name: str
    for_person: str | None = None


class ConnEdge(BaseModel):
    id: str
    src: str
    dst: str
    rel: str
    style: EdgeStyle
    stance: Stance | None = None
    stance_explicit: bool = False
    label: str
    agent: EdgeAgent | None = None
    confirmed: bool = True


class ConnectionsOut(BaseModel):
    focus: ConnNode
    mode: Mode
    default_mode: Mode
    modes: list[Mode]
    nodes: list[ConnNode]
    edges: list[ConnEdge]
    truncated: int = 0
    health: str | None = None


ClusterOut.model_rebuild()


class LinkPatch(BaseModel):
    """PATCH /links/{id}: `stance` (null = from the outcome again) and/or `confirmed: true`
    (a person confirms a link an agent made)."""

    stance: Stance | None = None
    confirmed: bool | None = None


class LinkStanceOut(BaseModel):
    id: str
    src: str
    rel: str
    dst: str
    stance: Stance | None = None
    stance_explicit: bool = False
    confirmed: bool = True
    label: str


class TraceItemOut(BaseModel):
    ref: str
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    ring: Ring = "none"
    suspect_reason: str | None = None
    depth: int
    via: str
    path: list[dict[str, str]]


class TraceSource(BaseModel):
    ref: str
    type: str
    id: str
    title: str
    url: str


class TraceOut(BaseModel):
    source: TraceSource
    direction: Literal["up", "down"]
    depth: int
    lines: list[str]
    items: list[TraceItemOut]
    total: int
    # how many items were left out (the walk stops at 600; the newest links are kept)
    truncated: int = 0
    health: str | None = None
