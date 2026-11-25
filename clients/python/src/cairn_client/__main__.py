"""`python -m cairn_client sync | status`: send or list the local outbox without the `cairn` CLI
(for a machine that has only this client)."""

from __future__ import annotations

import argparse
import sys

from . import _outbox, settings, sync
from ._config import CairnError


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m cairn_client")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="send what waits in the local outbox")
    s.add_argument("--project", "-p", default=None)
    st = sub.add_parser("status", help="list what waits in the local outbox")
    st.add_argument("--project", "-p", default=None)
    a = p.parse_args(argv)
    if a.cmd == "status":
        root = _outbox.outbox_root()
        found = False
        if root.is_dir():
            for d in sorted(x for x in root.iterdir() if x.is_dir()):
                if a.project and d.name != a.project:
                    continue
                n = _outbox.Outbox(d.name).count()
                if n:
                    found = True
                    print(f"{d.name}: {n} record(s) waiting")
        if not found:
            print(f"Nothing waits in the local outbox ({root}).")
        return 0
    try:
        res = sync(project=a.project)
    except CairnError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for line in res.lines:
        print(f"  {line}")
    project = a.project or settings().project
    msg = f"{project}: sent {res.sent} record(s)"
    if res.duplicates:
        msg += f", {res.duplicates} were already there"
    if res.parked:
        msg += f", {res.parked} refused (moved to failed/)"
    msg += f"; {res.left} waiting." if res.left else "; nothing waits."
    print(msg)
    if res.other:
        print(
            f"  {res.other} record(s) were written for another server or with another token: "
            "send them with `cairn sync` where that login is."
        )
    if res.error:
        print(f"  Stopped at {res.stopped_at}: {res.error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
