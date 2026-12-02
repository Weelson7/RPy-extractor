"""Patch sets after a game update (doc 18.8 UPDATE). A patched copy remembers what was applied to
it (`.viwo-patched/applied.json`: each set, when, the hash each patched file had in the game, and
where each patch landed), and every applied set travels with the copy in its AOB form, whose
patterns were grown until unique. So when the game changes: `status` says so (the hashes no
longer match), `plan_update` finds each patch again by its pattern in the game as it is now and
says whether it sits where it was (`same`), elsewhere (`moved`, from where to where) or nowhere
(`lost`, with the reason), and `update` rebuilds the copy from the updated game and applies the
sets again. Nothing is written unless every patch is found."""

import json
import shutil
import tempfile
import time
from pathlib import Path

from viwo import __version__
from viwo.contracts import workspace as ws
from viwo.contracts.errors import ViwoError

from . import patchsets
from .pipeline.collect import sha256
from .roundtrip import MARKER, prepare_copy
from .steps import tell
from .workspace import read_json, write_atomic

LOG = "applied.json"
REBUILT = "the copy was rebuilt from the game: a repack or mods put into it must be applied again"


def _hash(game: Path, rel: str) -> str:
    path = ws.member_path(game, rel)
    return sha256(path) if path is not None and path.is_file() else ""


def _aob(copy: Path, name: str) -> Path:
    return copy / MARKER / f"{name}.aob.patch.json"


def record(game: Path, copy: Path, name: str, report: dict) -> None:
    """Remember a set that was just applied (called by patchsets.apply)."""
    aob = read_json(_aob(copy, name), {}).get("patches", [])
    left, offsets = list(report["results"]), []
    for patch in aob:  # the AOB form holds only the patches a unique pattern was found for
        hit = next(
            (r for r in left if r["file"] == patch["file"] and r["new"] == patch["patched"]), None
        )
        offsets.append(hit["offset"] if hit else None)
        if hit:
            left.remove(hit)
    files = sorted({r["file"] for r in report["results"]})
    entry = {
        "set": name,
        "applied": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "viwo": __version__,
        "files": {rel: _hash(game, rel) for rel in files},
        "offsets": offsets,
        "noPattern": len(report["results"]) - len(aob),
    }
    log = [e for e in read_json(copy / MARKER / LOG, []) if e.get("set") != name]
    write_atomic(copy / MARKER / LOG, json.dumps([*log, entry], indent=1))


def applied(copy: Path) -> list[dict]:
    """The sets applied to this copy, in order. A copy made before sets were recorded lists its
    exported AOB forms by age, with nothing known about the game they were made for."""
    log = [e for e in read_json(copy / MARKER / LOG, []) if isinstance(e, dict) and e.get("set")]
    known = {e["set"] for e in log}
    older = sorted((copy / MARKER).glob("*.aob.patch.json"), key=lambda p: p.stat().st_mtime)
    names = [p.name.removesuffix(".aob.patch.json") for p in older]
    return [
        {"set": n, "applied": "", "files": {}, "offsets": []} for n in names if n not in known
    ] + log


def status(game: Path, copy: Path) -> dict:
    """Whether the game changed since each set was applied: the update watch."""
    sets = []
    for entry in applied(copy):
        changed = sorted(f for f, h in entry["files"].items() if _hash(game, f) != h)
        state = "unknown" if not entry["files"] else "game changed" if changed else "current"
        sets.append(
            {"set": entry["set"], "applied": entry["applied"], "state": state, "changed": changed}
        )
    if not sets:
        raise ViwoError("not_found", f"no patch set was applied to {copy}")
    stale = any(s["state"] != "current" for s in sets)
    return {"game": str(game), "copy": str(copy), "sets": sets, "changed": stale}


def _located(rt, game: Path, copy: Path, entry: dict) -> dict:
    """One set's patches found again in the game by their patterns."""
    name, path = entry["set"], _aob(copy, entry["set"])
    if not path.is_file():
        return {"set": name, "ok": False, "patches": [], "why": "its AOB form is not in the copy"}
    planned = patchsets.plan(game, patchsets.load(path), rt.os)
    rows = []
    for index, r in enumerate(planned["results"]):
        was = entry["offsets"][index] if index < len(entry["offsets"]) else None
        found = r["status"] in ("ready", "already")
        state = "lost" if not found else "same" if was in (None, r["offset"]) else "moved"
        rows.append(
            {"file": r["file"], "state": state, "was": was, "now": r["offset"], "why": r["reason"]}
        )
    none = entry.get("noPattern", 0)
    why = f"{none} patch(es) had no unique pattern and cannot be found again" if none else ""
    return {"set": name, "ok": planned["ok"] and not none, "patches": rows, "why": why}


def plan_update(rt, game: Path, copy: Path) -> dict:
    """Every applied set located in the game as it is now; nothing is written."""
    sets = [_located(rt, game, copy, entry) for entry in applied(copy)]
    if not sets:
        raise ViwoError("not_found", f"no patch set was applied to {copy}")
    rows = [{"set": one["set"], **patch} for one in sets for patch in one["patches"]]
    count = {state: sum(r["state"] == state for r in rows) for state in ("same", "moved", "lost")}
    head = {"game": str(game), "copy": str(copy), "patches": rows, "sets": sets}
    return {**head, **count, "ok": all(one["ok"] for one in sets)}


def update(rt, game: Path, copy: Path, sink=None) -> dict:
    """Rebuild the copy from the game as it is now and apply every set again, by pattern."""
    planned = plan_update(rt, game, copy)
    if not planned["ok"]:
        bad = [
            f"{s['set']}: {s['why'] or 'a patch is lost'}" for s in planned["sets"] if not s["ok"]
        ]
        raise ViwoError(
            "failed",
            "the patches cannot all be found in this version: " + "; ".join(bad[:5]),
            hint="nothing was written; `--plan` lists each patch",
        )
    rt.temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="viwo-update-", dir=rt.temp_root) as tmp:
        kept = []
        for one in planned["sets"]:  # the AOB forms leave the copy before it is rebuilt
            kept.append(Path(tmp) / f"{one['set']}.patch.json")
            shutil.copy2(_aob(copy, one["set"]), kept[-1])
        prepare_copy(rt, game, copy, sink, "patch")
        reports = [patchsets.apply(rt, game, path, copy, sink) for path in kept]
    tell(sink, REBUILT, "patch", "warn")
    done = {**planned, "applied": len(reports), "verified": all(r["verified"] for r in reports)}
    return {**done, "warnings": [REBUILT]}
