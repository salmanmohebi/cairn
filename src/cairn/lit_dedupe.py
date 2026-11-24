"""Module E (literature): find papers and suggestions we already know.

A paper is known when a paper (or a suggestion) of the project has the same arXiv id, DOI or
normalized title. Used when people or agents add or suggest a paper.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import metadata_fetch as mf
from cairn.models.lit import Paper, Suggestion


def keys_of(arxiv_id: str | None, doi: str | None, title: str | None) -> list[str]:
    """Dedupe keys of a paper: 'arxiv:<id>', 'doi:<doi>', 'title:<normalized title>'."""
    out = []
    if a := mf.normalize_arxiv_id(arxiv_id):
        out.append(f"arxiv:{a}")
    if d := mf.normalize_doi(doi):
        out.append(f"doi:{d}")
    t = mf.normalize_title(title)
    if len(t) >= 8:  # very short titles are too weak to match on
        out.append(f"title:{t}")
    return out


class DedupeIndex:
    """All known papers (and suggestions) of a project, by dedupe key.

    suggestions: "all" (also rejected ones), "pending" (open suggestions), or "none".
    """

    def __init__(self, db: Session, project_id: str, suggestions: str = "all"):
        self._map: dict[str, tuple[str, str]] = {}
        for p in db.scalars(select(Paper).where(Paper.project_id == project_id)):
            self.add("paper", p.id, p.arxiv_id, p.doi, p.title)
        if suggestions != "none":
            stmt = select(Suggestion).where(Suggestion.project_id == project_id)
            if suggestions == "pending":
                stmt = stmt.where(Suggestion.status == "pending")
            for s in db.scalars(stmt):
                self.add("suggestion", s.id, s.arxiv_id, s.doi, s.title)

    def add(self, kind: str, row_id: str, arxiv_id: str, doi: str, title: str) -> None:
        for k in keys_of(arxiv_id, doi, title):
            # a paper always wins over a suggestion with the same key
            if k not in self._map or (kind == "paper" and self._map[k][0] != "paper"):
                self._map[k] = (kind, row_id)

    def match(self, arxiv_id: str, doi: str, title: str) -> tuple[str, str] | None:
        """('paper' | 'suggestion', id) of the first known row with the same key, else None."""
        hits = [self._map[k] for k in keys_of(arxiv_id, doi, title) if k in self._map]
        for h in hits:
            if h[0] == "paper":
                return h
        return hits[0] if hits else None


def suggestion_body(s: Suggestion) -> str:
    """The search text of a suggestion (authors, abstract, reason)."""
    return "\n".join([", ".join(s.authors or []), s.abstract or "", s.reason or ""])
