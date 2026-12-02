"""D3 headless (doc 16.2b, dynamic arm): a memory dump of a running game (the OS layer writes
it: a full minidump on Windows, the readable mappings on Linux) and an API trace through Frida's
frida-trace (wxWindows licence; a separate process, its Python packages pinned), for a set
number of seconds. Both read a running process and write only into the workspace, behind the
`capture` feature switch like the rest of the dynamic arm. `run` is the one dispatch the CLI
(`viwo dump|trace|hook|record|agent`) and the API (POST /api/runtime/<kind>) share."""

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from viwo.contracts import workspace as ws
from viwo.contracts.errors import ViwoError
from viwo.contracts.slots import Backend
from viwo.contracts.types import DependencySpec
from viwo.contracts.workspace import next_free

from .. import thirdparty
from ..pipeline.guard import guarded
from ..steps import tell

FRIDA = DependencySpec.of("frida-tools")


@dataclass(frozen=True)
class RuntimeRequest:
    """One headless dynamic run; each kind reads the fields it needs (dump, trace, profile:
    pid or name; trace, hook, profile, record: seconds; hook: script; agent: game, exe, copy,
    timeout)."""

    workspace: Path
    pid: int = 0
    name: str = ""
    functions: tuple[str, ...] = ("CreateFileW",)
    seconds: float = 10
    game: Path = Path()
    exe: Path = Path()
    copy: Path | None = None  # the agent's patched copy (default: beside the workspace)
    script: Path = Path()  # hook: the user's own Frida script
    timeout: float = 600


def run(rt, kind: str, req: RuntimeRequest, sink=None, cancel=None) -> dict:
    from .agents import run_agent
    from .audio import record
    from .hook import hook
    from .profile import profile

    runs = {
        "dump": lambda: dump(rt, req.workspace, req.pid, req.name, sink),
        "trace": lambda: trace(rt, req, cancel, sink),
        "hook": lambda: hook(rt, req, sink, cancel),
        "agent": lambda: run_agent(rt, req, sink, cancel),
        "record": lambda: record(rt, req.workspace, req.seconds),
        "profile": lambda: profile(rt, req, cancel, sink),
    }
    guarded(game_of(req), req.workspace)  # before anything runs, records or waits
    return runs[kind]()


def game_of(req: RuntimeRequest) -> Path | None:
    """The game folder of a request (the agent's), None for a run on a process id."""
    return req.game if req.game != Path() else None


def _enabled(rt) -> None:
    from ..context import require

    require(rt, "capture", "the dynamic arm")


def runtime_dir(workspace: Path, *parts: str, game: Path | None) -> Path:
    """`<workspace>/.runtime/<parts>`, made: where every dynamic run writes its files, handed
    out by the guard (`game` None: a run on a process id, see guard.guarded). A new (or
    ViWo-only) folder becomes a ViWo workspace, so an extraction can follow into it; a folder
    with the user's own files is never claimed."""
    root = guarded(game, workspace).resolve()
    fresh = not root.is_dir() or all(ws.is_reserved(p.name) for p in root.iterdir())
    out = root.joinpath(".runtime", *parts)
    out.mkdir(parents=True, exist_ok=True)
    if fresh and not ws.has_marker(root):
        from ..workspace import claim

        claim(root)
    return out


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def run_dir(workspace: Path, kind: str, pid: int) -> Path:
    """A new folder per run (`<pid>-<stamp>`, then `_1`... within one second): a run never
    reads or overwrites what an earlier one wrote."""
    out = next_free(runtime_dir(workspace, kind, game=None) / f"{pid}-{stamp()}")
    out.mkdir()
    return out


def resolve_pid(rt, pid: int = 0, image: str = "") -> int:
    if pid:
        return pid
    found = rt.os.pids_of(image) if image else []
    if len(found) != 1:
        raise ViwoError(
            "not_found" if not found else "needs_decision",
            f"{len(found)} running process(es) named {image!r}",
            hint="give --pid",
        )
    return found[0]


def dump(rt, workspace: Path, pid: int = 0, image: str = "", sink=None) -> dict:
    _enabled(rt)
    pid = resolve_pid(rt, pid, image)
    out = run_dir(workspace, "dump", pid)
    tell(sink, f"Dumping the memory of process {pid} into {out}", "dump")
    try:
        path = rt.os.dump_process(pid, out)
    except OSError as exc:
        raise ViwoError("failed", f"cannot dump process {pid}: {exc}") from exc
    size = path.stat().st_size
    tell(sink, f"Dump written: {path.name}, {size >> 20:,} MB", "dump")
    return {"pid": pid, "dump": str(path), "size": size, "outputDir": str(out)}


def frida(rt, module: str) -> tuple[list[str], dict]:
    """One of the pinned Frida's own command-line tools as a separate process: how it starts
    and the environment that makes it find its packages under third_party/."""
    folder = thirdparty.python_dir(thirdparty.home_of(rt.config))
    path = os.pathsep.join([str(folder), os.environ.get("PYTHONPATH", "")])
    return [sys.executable, "-m", f"frida_tools.{module}"], {"PYTHONPATH": path}


EMPTY_TRACE = (
    "the trace caught no call: Frida needs several seconds to attach, so a short run may end "
    "before it listens, or the process did not call these functions; try more --seconds"
)


def trace(rt, req: RuntimeRequest, cancel=None, sink=None) -> dict:
    """frida-trace -p <pid> -i <function>... for `seconds`, its log in the workspace."""
    _enabled(rt)
    if not req.functions:  # frida-trace without -i traces nothing and writes no log
        raise ViwoError("invalid_request", "give at least one function to trace")
    pid = resolve_pid(rt, req.pid, req.name)
    out = run_dir(req.workspace, "trace", pid)
    argv, env = frida(rt, "tracer")
    argv += ["-p", str(pid), "-o", str(out / "trace.log")]
    argv += [arg for name in req.functions for arg in ("-i", name)]
    named = ", ".join(req.functions)
    tell(sink, f"Tracing {named} in process {pid} for {req.seconds:g} s (frida-trace)", "trace")
    result = rt.os.process.run(argv, cwd=out, timeout=req.seconds, cancel=cancel, env=env)
    log = out / "trace.log"
    if not log.is_file():
        raise ViwoError(
            "failed", "frida-trace wrote no log", hint=(result.stderr or result.stdout)[-300:]
        )
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    tell(sink, f"Trace ended: {len(lines):,} call(s) in {log.name}", "trace")
    done = {"pid": pid, "log": str(log), "events": len(lines), "outputDir": str(out)}
    if not lines:  # never silent: an empty log is said, with what usually causes it
        tell(sink, EMPTY_TRACE, "trace", "warn")
        done["warnings"] = [EMPTY_TRACE]
    return done


class FridaTrace(Backend):
    """Owns the Frida dependency so preflight, SYSTEM and `viwo install` see it. It serves no
    slot: trace() above and hook() (hook.py) are the ways to run Frida's own tools (separate
    processes); there is no other tool to bind or fail over to."""

    backend_id, license, isolation = "frida-trace", "wxWindows-3.1", "subprocess"

    requires = (FRIDA,)
