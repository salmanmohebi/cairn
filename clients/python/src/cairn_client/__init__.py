"""cairn-client: record notebook and script runs in Cairn, with an offline outbox.

    import cairn_client as cairn

    with cairn.run(name="baseline", group="sweep-1", config={"lr": 0.1}, seed=1) as r:
        ...                         # your code
        r.log(rmse=0.12)            # metrics (sent once, when the run ends)
        r.save("fig.png")           # a file the run made

    %load_ext cairn_client          # in Jupyter: the %%cairn_run cell magic

Cairn is found like the `cairn` CLI finds it: $CAIRN_URL, $CAIRN_TOKEN, $CAIRN_PROJECT, else
~/.config/cairn/config.toml. When Cairn cannot be reached the records wait in the CLI's local
outbox; `cairn sync` (or `python -m cairn_client sync`) sends them. See docs/notebook.md.
"""

from __future__ import annotations

from typing import Any

__version__ = "0.2.0"

from ._config import CairnError, settings
from ._run import Run, current, run, start

__all__ = [
    "CairnError",
    "Run",
    "__version__",
    "current",
    "load_ipython_extension",
    "run",
    "settings",
    "start",
    "sync",
    "waiting",
]


def sync(
    project: str | None = None,
    url: str | None = None,
    token: str | None = None,
    budget_s: float | None = None,
) -> Any:
    """Send what waits in the local outbox for this server, project and token (what this
    client and the `cairn` CLI wrote with the same token). Returns a result with .sent,
    .duplicates, .parked, .left and .error."""
    from ._api import Api

    s = settings(url, token, project)
    api = Api(s.url, s.token, s.project, offline=False)
    try:
        return api.sync(budget_s=budget_s)
    finally:
        api.close()


def waiting(project: str | None = None) -> int:
    """How many records wait in the local outbox for this project (all servers and tokens)."""
    from ._outbox import Outbox

    if not project:
        project = settings().project
    return Outbox(project).count()


def load_ipython_extension(ipython: Any) -> None:
    """`%load_ext cairn_client` registers the %%cairn_run cell magic."""
    from .magic import load_ipython_extension as load

    load(ipython)
