"""Project folders ("vault", SPEC-V2 S): Markdown files are the truth, the DB is an index.

Public names (stable for other modules):
    from cairn.vault import flush_commits, ingest_path, project_dir
    from cairn.vault.registry import register_serializer, register_child
    from cairn.vault.context import person, parse_person, ref_link, parse_ref
"""

from cairn.vault.engine import (  # noqa: F401
    flush_commits,
    ingest_path,
    install_hooks,
    project_dir,
    vault_root,
)
