"""Where the client finds Cairn: the same places as the `cairn` command line tool.

    arguments  >  $CAIRN_URL / $CAIRN_TOKEN / $CAIRN_PROJECT  >  the config file

The config file is $CAIRN_CONFIG, else $XDG_CONFIG_HOME/cairn/config.toml, else
~/.config/cairn/config.toml (`cairn login` and `cairn use` write it).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class CairnError(Exception):
    """A call to Cairn failed. `status` is the HTTP status (None: Cairn could not be reached)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class Settings:
    url: str
    token: str
    project: str


def config_path() -> Path:
    if os.environ.get("CAIRN_CONFIG"):
        return Path(os.environ["CAIRN_CONFIG"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "cairn" / "config.toml"


_KEY_LINE = re.compile(r"""^\s*([A-Za-z0-9_-]+)\s*=\s*(".*"|'[^']*')\s*(?:#.*)?$""")


def _parse_toml_top(text: str) -> dict[str, Any]:
    """The top-level `key = "text"` lines of a TOML file (enough for the CLI's config file):
    used on Python < 3.11 without the `tomli` package."""
    out: dict[str, Any] = {}
    for line in text.splitlines():
        if line.lstrip().startswith("["):
            break  # a table: the top-level keys are above it
        m = _KEY_LINE.match(line)
        if not m:
            continue
        raw = m.group(2)
        if raw.startswith("'"):
            out[m.group(1)] = raw[1:-1]
            continue
        # a basic string: the end quote is the last unescaped quote
        try:
            out[m.group(1)] = json.loads(raw)
        except ValueError:
            continue
    return out


def load_config_file() -> dict[str, Any]:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        import tomllib  # type: ignore[import-not-found]  # Python 3.11+
    except ImportError:
        try:
            import tomli as tomllib  # type: ignore[import-not-found,no-redef]
        except ImportError:
            return _parse_toml_top(text)
    try:
        data = tomllib.loads(text)
    except Exception as e:  # noqa: BLE001 - any parse error
        raise CairnError(f"Cannot read the config file {path}: {e}") from None
    return data if isinstance(data, dict) else {}


def settings(
    url: str | None = None, token: str | None = None, project: str | None = None
) -> Settings:
    """The server URL, token and project to use; CairnError when one is missing."""
    cfg = load_config_file()
    url = url or os.environ.get("CAIRN_URL") or cfg.get("url") or ""
    token = token or os.environ.get("CAIRN_TOKEN") or cfg.get("token") or ""
    project = project or os.environ.get("CAIRN_PROJECT") or cfg.get("project") or ""
    if not url or not token:
        raise CairnError(
            "Not logged in to Cairn. Set CAIRN_URL and CAIRN_TOKEN, run `cairn login`, "
            "or pass url= and token=."
        )
    if not project:
        raise CairnError("No project. Set CAIRN_PROJECT, run `cairn use SLUG`, or pass project=.")
    return Settings(str(url).rstrip("/"), str(token).strip(), str(project))
