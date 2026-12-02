"""analysis.jvm (doc 6.2): jadx (Apache-2.0, its jar on the pinned JDK) decompiles Dalvik and
JVM bytecode (dex, apk, jar, class) to Java source, a separate process reading copies of the
inputs. One run takes every input of a target at once, so the references between an app's
`classes*.dex` resolve. Never silent: what goes in, how many classes came out and how long it
took, jadx's own error lines and count; a result with errors is said to be partial."""

import re
import time

from viwo.contracts.analysis import AnalysisTarget, Analyzer
from viwo.contracts.types import DependencySpec, Outcome, OutcomeKind

from ._process import ANSI, failed, run_tool
from .ghidra import JDK, java_env

JADX = DependencySpec.of("jadx")
DEFAULT_TIMEOUT = 4 * 3600
# progress and every error (with the method it hit) but no per-class chatter; resources are
# the extraction's (the android decoders, the jar's own members), so only the code is asked for
ARGS = ("--log-level", "error", "--no-res")
COUNT = re.compile(r"finished with errors, count: (\d+)")
SHOWN = 40  # error lines relayed before the rest are only counted (a broken app has thousands)
INDEX = "classes.txt"  # one line per Java source written, relative to sources/


class _Relay:
    """jadx's lines into the activity log: progress as info, errors as warnings up to SHOWN,
    stack frames and the blank line that clears the progress left out."""

    def __init__(self, ctx) -> None:
        self.ctx, self.count, self.errors, self.held = ctx, None, 0, 0
        self.last: list[str] = []  # the last error lines: why a run that wrote nothing failed

    def __call__(self, line: str) -> None:
        text = ANSI.sub("", line).rstrip()
        if not text or text[0].isspace():
            return
        if found := COUNT.search(text):
            self.count = int(found.group(1))
        loud = not text.startswith("INFO")
        self.errors += int(text.startswith("ERROR") and found is None)
        self.last = [*self.last, text[:200]][-3:] if loud else self.last
        if loud and found is None and self.errors > SHOWN:
            self.held += 1
            return
        self.ctx.log(text[:200], "warn" if loud else "info", "analyze")


def given(target: AnalysisTarget) -> list[str]:
    """The folder when every input sits in it (the copies do), so twenty thousand classes do
    not overrun a command line; else each file. jadx reads every input file of a folder."""
    folders = {path.parent for path in target.paths}
    if len(target.paths) > 1 and len(folders) == 1:
        return [str(folders.pop())]
    return [str(path) for path in target.paths]


def _inputs(target: AnalysisTarget) -> str:
    names = ", ".join(p.name for p in target.paths[:3])
    more = len(target.paths) - 3
    return f"{names} and {more} more" if more > 0 else names


def _partial(relay: _Relay, code: int) -> str:
    """Why the source is incomplete ("" when it is whole): jadx's count, else its error lines,
    else its exit code."""
    errors = relay.count if relay.count is not None else relay.errors
    if not errors and not code:
        return ""
    said = f"{errors} error(s)" if errors else f"exit code {code}"
    return (
        f"partial: jadx finished with {said}; what it could not decompile is left as a "
        "`JADX ERROR` comment in that class's source"
    )


class Jadx(Analyzer):
    """Every input of the target to `sources/<package>/<Class>.java`, plus `classes.txt`."""

    backend_id, license, isolation = "jadx", "Apache-2.0", "subprocess"
    kinds = ("jvm_bytecode",)
    self_check_args = ("--version",)

    requires = (JADX, JDK)

    def analyze(self, target: AnalysisTarget, ctx) -> Outcome:
        tool, env = ctx.os.tools.locate(JADX), java_env(ctx)
        if tool is None or env is None:
            return Outcome(OutcomeKind.UNAVAILABLE, error=JADX.hint if tool is None else JDK.hint)
        count = len(target.paths)
        ctx.log(f"jadx: decompiling {count} file(s) ({_inputs(target)}) to Java", stage="analyze")
        argv = [*tool.argv_prefix, *ARGS, "--output-dir", str(ctx.staging)]
        relay, began = _Relay(ctx), time.monotonic()
        result = run_tool(ctx, [*argv, *given(target)], env, DEFAULT_TIMEOUT, relay)
        root = ctx.staging / "sources"
        sources = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.java"))
        if result.timed_out or not sources:
            if result.timed_out or not relay.last:
                return failed(result, "jadx produced no Java source")
            why = " / ".join(relay.last)
            return Outcome(OutcomeKind.FAILED, error=f"jadx produced no Java source: {why}")
        (ctx.staging / INDEX).write_text("\n".join(sources) + "\n", encoding="utf-8")
        took = time.monotonic() - began
        notes = [f"{len(sources)} classes as Java source from {count} input(s) in {took:.0f} s"]
        if relay.held:
            notes.append(f"{relay.held} more jadx error line(s) not shown in the log")
        if partial := _partial(relay, result.returncode):
            notes.append(partial)
        for note in notes:
            ctx.log(note, "warn" if note is not notes[0] else "info", "analyze")
        return Outcome(OutcomeKind.OK, len(sources), notes=tuple(notes))
