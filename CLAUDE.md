# cairn: instructions for agents

Cairn is a collaborative research log (people + their agents). Read docs/SPEC.md and docs/SPEC-V2.md before any change; they are the contract (v2 wins where they differ). Project folders (Markdown files) are the source of truth; the DB is an index.

- Python: `uv` only (`uv run pytest`, `uv run ruff check`). Frontend: `npm --prefix web ...`.
- `make test` and `make check` must pass before a commit.
- Every API write: permission check -> change -> `events.record_event` -> `search.index_entity` -> commit.
- Never put real project data (names, paths, minutes of real projects) in the repo. Pilot data lives
  outside the repo in `~/workspace/personal/cairn-pilot/` and is never committed.
- Do not add dependencies casually; if you must, say so in your final report.
- UI text and docs: simple, clear English.
- Commit messages: short imperative subject; end with the Co-Authored-By line from the session.
