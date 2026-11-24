"""Obsidian graph colours for a project folder (Connections, design 3.7).

Opening a Cairn project folder in Obsidian gives the global "brain map": typed links are
front-matter wikilinks and text links are body wikilinks. This module writes
`.obsidian/graph.json` with six colour groups (the same families as the Connections panel) and
`hideUnresolved: true`, so links to items without a file of their own (`[[pointer:...]]`) do not
show as empty ghost nodes.

Rule (owner decision 4): the file is written ONLY when the folder has none. A file that exists
is never changed, also when a person edited or emptied it. Called for new folders, and at
rebuild and export.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

GRAPH_JSON = ".obsidian/graph.json"


def _rgb(hex_colour: str) -> int:
    return int(hex_colour.lstrip("#"), 16)


# (Obsidian search query, colour): data, work, claims, thinking, problems, sources.
# Mid-tone colours that read on Obsidian's light and dark themes.
COLOUR_GROUPS: tuple[tuple[str, str], ...] = (
    ("path:datasets OR path:locations", "#0f9488"),  # data: teal
    ("path:runs OR path:steps OR path:repos", "#2563eb"),  # work: blue
    ("path:results", "#7c3aed"),  # claims: violet
    ("path:ideas OR path:decisions OR path:discussions", "#d97706"),  # thinking: amber
    ("path:issues", "#dc2626"),  # problems: red
    (
        "path:literature OR path:docs OR path:meetings OR path:submissions OR path:story",
        "#64748b",
    ),  # sources: slate
)


def graph_settings() -> dict[str, Any]:
    """The content of graph.json. Obsidian fills every key that is not given with its default."""
    return {
        "collapse-filter": False,
        "search": "-path:.cairn -path:comments -path:attachments",
        "showTags": False,
        "showAttachments": False,
        "hideUnresolved": True,
        "showOrphans": True,
        "collapse-color-groups": False,
        "colorGroups": [{"query": q, "color": {"a": 1, "rgb": _rgb(c)}} for q, c in COLOUR_GROUPS],
        "collapse-display": True,
        "showArrow": True,
    }


def ensure_graph_json(pdir: Path) -> bool:
    """Write `.obsidian/graph.json` when the folder has none. Returns True when written.
    Never overwrites; a failure is logged and never breaks the caller."""
    from cairn.vault.fmt import atomic_write

    path = Path(pdir) / GRAPH_JSON
    try:
        if path.exists() or path.is_symlink():
            return False
        if not Path(pdir).is_dir():
            return False
        atomic_write(path, (json.dumps(graph_settings(), indent=2) + "\n").encode("utf-8"))
        return True
    except OSError:
        log.exception("could not write %s", path)
        return False
