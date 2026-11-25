"""The IPython cell magic `%%cairn_run`: record one notebook cell as a run in Cairn.

    %load_ext cairn_client

    %%cairn_run --name baseline --group sweep-1 --config lr=0.1 --seed 1 --log-printed
    model = train(lr=0.1)
    print(f"rmse={rmse(model):.3f}")

The cell runs as usual. The run is done when the cell ends well, failed when it raises. A
failing cell still fails: the exception shows once and is raised again, so "Run All", `jupyter
execute`, nbclient and papermill stop there as they would without the magic. Inside the cell, `cairn_run` is the run: `cairn_run.log(rmse=0.12)`,
`cairn_run.save("fig.png")`. The end of the output is kept on the run (`--no-output`: not).
With `--log-printed`, printed lines made only of `name=value` (or `name: value`) pairs, e.g.
"rmse=0.12" or "epoch=3 loss=0.41", are logged as metrics (a later value wins).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import sys
import traceback
from collections.abc import Iterator
from typing import Any

import IPython
from IPython.core.error import UsageError
from IPython.core.magic import Magics, cell_magic, magics_class

from ._run import STAGES, Run

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?inf|nan"
_PAIR = re.compile(rf"([A-Za-z_][\w.\-/]*)\s*(?:=|:\s)\s*({_NUM})(?=$|[\s,;|])", re.IGNORECASE)
OUTPUT_KEEP = 200_000


def _number(text: str) -> Any:
    low = text.lower()
    if low in ("nan", "inf", "+inf", "-inf"):
        return low.lstrip("+")
    try:
        return int(text)
    except ValueError:
        return float(text)


def metrics_from_text(text: str) -> dict[str, Any]:
    """Metrics from printed lines made only of name=value / name: value pairs."""
    out: dict[str, Any] = {}
    for raw in re.split(r"[\r\n]+", text or ""):
        line = raw.strip()
        if not line:
            continue
        pairs = _PAIR.findall(line)
        if not pairs or _PAIR.sub("", line).strip(" \t,;|"):
            continue  # other words on the line: not a metrics line
        for key, value in pairs:
            out[key] = _number(value)
    return out


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def parse_config(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise UsageError(f"--config {item}: give KEY=VALUE")
        out[key.strip()] = _value(value.strip())
    return out


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(f"%%cairn_run: {message}\n{self.format_usage()}")


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="%%cairn_run", add_help=False)
    p.add_argument(
        "--name", "-n", default="", help="name of the run (default: the cell's first comment line)"
    )
    p.add_argument("--group", "-g", default="", help="group, e.g. a sweep name")
    p.add_argument("--why", "-m", default="", help="why you run it")
    p.add_argument("--config", "-c", action="append", default=[], help="KEY=VALUE (repeat)")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument(
        "--in", dest="inputs", action="append", default=[], help="input, e.g. dataset:era5 (repeat)"
    )
    p.add_argument(
        "--save",
        action="append",
        default=[],
        help="after the cell: keep these files on the run (a glob, repeat)",
    )
    p.add_argument("--stage", default="train", choices=STAGES)
    p.add_argument(
        "--log-printed", action="store_true", help="log printed lines like rmse=0.12 as metrics"
    )
    p.add_argument(
        "--no-output", action="store_true", help="do not keep the end of the output on the run"
    )
    p.add_argument("--project", "-p", default=None)
    p.add_argument("--offline", action="store_true", help="write to the local outbox only")
    return p


class _Tee:
    """Writes to the real stream and keeps the last OUTPUT_KEEP characters."""

    def __init__(self, stream: Any, sink: list[str]):
        self.stream = stream
        self.sink = sink

    def write(self, s: str) -> int:
        self.stream.write(s)
        if isinstance(s, str) and s:
            self.sink.append(s)
            if sum(len(x) for x in self.sink[-50:]) > 2 * OUTPUT_KEEP or len(self.sink) > 5000:
                text = "".join(self.sink)[-OUTPUT_KEEP:]
                self.sink[:] = [text]
        return len(s) if isinstance(s, str) else 0

    def flush(self) -> None:
        self.stream.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)


_IPYTHON_DIR = os.path.dirname(os.path.abspath(IPython.__file__)) + os.sep


@contextlib.contextmanager
def _quiet_tracebacks(shell: Any) -> Iterator[None]:
    """The inner run_cell does not show the cell's exception: the magic raises it again and the
    shell shows it then, once (with the cell's own lines)."""
    names = ("showtraceback", "showsyntaxerror")
    saved = {n: shell.__dict__[n] for n in names if n in shell.__dict__}

    def quiet(*args: Any, **kwargs: Any) -> None:
        return None

    for n in names:
        setattr(shell, n, quiet)
    try:
        yield
    finally:
        for n in names:
            if n in saved:
                setattr(shell, n, saved[n])
            else:
                with contextlib.suppress(AttributeError):
                    delattr(shell, n)


def _error_text(err: BaseException) -> str:
    """The traceback as plain text for the run's output (without IPython's own frames)."""
    try:
        te = traceback.TracebackException.from_exception(err)
        te.stack = traceback.StackSummary.from_list(
            [f for f in te.stack if not os.path.abspath(f.filename).startswith(_IPYTHON_DIR)]
        )
        return "".join(te.format())
    except Exception:  # noqa: BLE001 - never hide the real error behind this one
        return f"{type(err).__name__}: {err}\n"


def _cell_title(cell: str) -> str:
    for line in cell.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            return s.lstrip("#").strip()[:300]
        return ""
    return ""


@magics_class
class CairnMagics(Magics):
    @cell_magic
    def cairn_run(self, line: str, cell: str) -> None:
        """Record this cell as a run in Cairn. Options: --name, --group, --why, --config
        KEY=VALUE, --seed, --in REF, --save GLOB, --stage, --log-printed, --no-output,
        --project, --offline. When the cell raises, the run is failed and the exception is
        raised again (the cell fails, as without the magic)."""
        __tracebackhide__ = True  # IPython: show the cell's frames, not this one
        a = _parser().parse_args(shlex.split(line))
        name = a.name or _cell_title(cell) or f"notebook cell {self.shell.execution_count}"
        r = Run(
            name,
            group=a.group,
            config=parse_config(a.config),
            seed=a.seed,
            why=a.why,
            inputs=a.inputs,
            stage=a.stage,
            project=a.project,
            offline=True if a.offline else None,
        )
        r.start()
        self.shell.user_ns["cairn_run"] = r
        sink: list[str] = []
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = _Tee(old_out, sink), _Tee(old_err, sink)
        try:
            with _quiet_tracebacks(self.shell):
                result = self.shell.run_cell(cell, store_history=False)
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        err = result.error_before_exec or result.error_in_exec
        try:
            output = "".join(sink)[-OUTPUT_KEEP:]
            if a.log_printed:
                found = metrics_from_text(output)
                if found:
                    r.log(found)
            for pattern in a.save:
                r.save(pattern)
            if err is not None:
                output = output + ("\n" if output and not output.endswith("\n") else "")
                output = (output + _error_text(err))[-OUTPUT_KEEP:]
            tail = "" if a.no_output else output
            if err is None:
                r.finish("done", exit_code=0, output=tail)
            elif isinstance(err, KeyboardInterrupt):
                r.finish(
                    "failed", reason="interrupted (KeyboardInterrupt)", exit_code=130, output=tail
                )
            else:
                r.finish("failed", reason=f"{type(err).__name__}: {err}", exit_code=1, output=tail)
        finally:
            if err is not None:
                # the cell failed: so does this one (Run All, nbclient and papermill stop here).
                # A syntax error has no frames worth showing; a runtime error keeps its own.
                if result.error_before_exec is not None:
                    raise err.with_traceback(None)
                raise err


def load_ipython_extension(ipython: Any) -> None:
    ipython.register_magics(CairnMagics)
