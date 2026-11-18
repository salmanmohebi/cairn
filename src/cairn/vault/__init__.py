"""Project folders ("vault", SPEC-V2 S): Markdown files are the truth, the DB is an index.

Public names (stable for other modules):
    from cairn.vault import flush_commits, ingest_path, project_dir
    from cairn.vault.registry import register_serializer, register_child
"""

from cairn.vault.engine import flush_commits, ingest_path, install_hooks, project_dir  # noqa: F401
