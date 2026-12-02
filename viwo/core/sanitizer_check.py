"""A sanitizer plan checked against the files it was computed from (doc 5.2).

At plan time every finding's own file and every file its justification rests on (`basis`: the
original a duplicate is "the same bytes as", a plugin rule's source) is stamped: size and
modification time. At apply time the stamps are compared again: an accepted action whose own
file changed refuses the whole plan (`plan is stale`); an action whose basis changed or is gone
is held back and said (which action, which file), and the others of the plan still apply.
"""

import stat
from pathlib import Path

from viwo.contracts.errors import ViwoError

from .sanitizer_journal import ws_file
from .steps import tell

SEEN = "seen"  # {path: [size, mtime_ns] | None} in the saved plan, never in the API page


def stamp(file: Path | None) -> list[int] | None:
    """[size, modification time in ns] of a regular file; None when it is not one (or gone)."""
    try:
        info = file.stat() if file is not None else None
    except OSError:
        return None
    if info is None or not stat.S_ISREG(info.st_mode):
        return None
    return [info.st_size, info.st_mtime_ns]


def remember(workspace: Path, findings: list[dict]) -> None:
    """Stamp each finding's file and its basis files (`size` stays: the API shows it)."""
    for finding in findings:
        own = stamp(ws_file(workspace, finding["path"]))
        finding["size"] = own[0] if own else -1
        rels = [finding["path"], *finding.get("basis", ())]
        finding[SEEN] = {rel: stamp(ws_file(workspace, rel)) for rel in rels}


def _own_changed(workspace: Path, finding: dict) -> bool:
    now = stamp(ws_file(workspace, finding["path"]))
    if now is None:  # gone: that action fails by name, the rest go on
        return False
    seen = (finding.get(SEEN) or {}).get(finding["path"])
    if seen is None:  # a plan saved before the stamps: its size alone
        return "size" in finding and now[0] != finding["size"]
    return now != seen


def refuse_stale(workspace: Path, chosen: list[dict]) -> None:
    """The whole plan refused when a file an accepted action acts on changed since the scan
    (a report-only finding acts on nothing)."""
    for finding in chosen:
        if finding["action"] != "none" and _own_changed(workspace, finding):
            raise ViwoError(
                "invalid_request", f"plan is stale: {finding['path']} changed; scan again"
            )


def _basis_changed(workspace: Path, finding: dict) -> str:
    """The first file this finding rests on that is not as the plan saw it ("" when none)."""
    seen = finding.get(SEEN) or {}
    for rel in finding.get("basis") or ():
        now = stamp(ws_file(workspace, rel))
        if now is None:
            return f"{rel} is gone"
        if now != seen.get(rel):
            return f"{rel} changed"
    return ""


def hold_back(workspace: Path, chosen: list[dict], sink=None) -> tuple[list[dict], list[str]]:
    """(the actions to apply, one line per action held back because its basis changed). Checked
    before any action runs: a basis an earlier action of this apply moves is still as planned."""
    go, held = [], []
    for finding in chosen:
        why = _basis_changed(workspace, finding)
        if not why:
            go.append(finding)
            continue
        line = (
            f"{finding['path']}: {finding['action']} not applied: {why} since the scan"
            f" ({finding['message']}); scan again"
        )
        held.append(line)
        tell(sink, line, "apply", "warn")
    return go, held
