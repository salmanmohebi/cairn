"""The notebook client keeps a copy of the outbox format (clients/python/.../_outbox.py): the
version and the local id pattern must stay the same as cairn.outbox, or `cairn sync` cannot send
its records."""

from __future__ import annotations

import ast
from pathlib import Path

from cairn import outbox

CLIENT = Path(__file__).resolve().parents[1] / "clients/python/src/cairn_client/_outbox.py"


def _constants() -> dict[str, object]:
    out: dict[str, object] = {}
    for node in ast.parse(CLIENT.read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = getattr(node.targets[0], "id", None)
            if name == "VERSION":
                out[name] = ast.literal_eval(node.value)
            elif name == "LOCAL_ID_RE" and isinstance(node.value, ast.Call):
                out[name] = ast.literal_eval(node.value.args[0])
    return out


def test_client_outbox_copy_matches_the_cli() -> None:
    found = _constants()
    assert found.get("VERSION") == outbox.VERSION
    assert found.get("LOCAL_ID_RE") == outbox.LOCAL_ID_RE.pattern
