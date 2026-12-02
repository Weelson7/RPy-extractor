""" "Change it in the app, then show me what changed" (doc 6.9). `snap` records the state of the
folders and registry keys the user names (every file's size, time and hash, a copy of each file
small enough to keep, every registry value); the user then changes one setting in the running
app; `diff` reads the same places again and says what is different: files added, removed or
changed, the byte ranges that changed in each kept file (each one usable as a patch set entry,
doc 18.8), and registry values added, removed or changed. It only reads those places; the
snapshot lives in the workspace (`.changes/<name>/`). Process memory is not looked at: that is
Cheat Engine's work (RUNTIME, doc 11)."""

import difflib
import json
import shutil
import time
from pathlib import Path

from viwo.contracts import workspace as ws
from viwo.contracts.errors import ViwoError
from viwo.contracts.paths import link_like

from . import changes_registry as registry
from .pipeline.collect import sha256
from .pipeline.guard import outside_games
from .steps import tell
from .workspace import claim, read_json, write_atomic

AREA = ".changes"
KEEP_MB = 8  # a file up to this size is copied, so its changed bytes can be shown
FILES = 200_000  # files per snapshot: said when reached
RANGES = 200  # changed ranges listed per file: said when reached
GAP = 8  # unchanged bytes that still join two changed runs into one range
TEXT, LINES = 1 << 20, 80  # a text file up to this size gets a line diff of at most LINES lines
NOT_KEPT = "its bytes were not kept at the snapshot (too large): snap with a larger --keep-mb"
NAME = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"


def _home(workspace: Path, name: str) -> Path:
    """The snapshot's folder in a ViWo workspace (a new or empty folder becomes one)."""
    if not name or any(c not in NAME for c in name) or name.startswith("."):
        raise ViwoError("invalid_request", "a snapshot name is letters, digits, _ . -")
    outside_games(workspace, "workspace")
    if not ws.has_marker(workspace):
        if workspace.is_dir() and any(workspace.iterdir()):
            raise ViwoError(
                "refused", f"{workspace} is not a ViWo workspace", hint="an empty folder"
            )
        claim(workspace)
    return workspace / AREA / name


def _files(folder: Path, notes: list[str]) -> dict[str, Path]:
    """Every file under `folder` by its relative path; links are not followed."""
    out, stack = {}, [folder]
    while stack and len(out) < FILES:
        here = stack.pop()
        try:
            entries = sorted(here.iterdir())
        except OSError as exc:
            notes.append(f"{here}: not read ({exc.strerror or exc})")
            continue
        for entry in entries:
            if link_like(entry):
                continue
            if entry.is_dir():
                stack.append(entry)
            elif entry.is_file():
                out[entry.relative_to(folder).as_posix()] = entry
    if len(out) >= FILES:
        notes.append(f"{folder}: more than {FILES:,} files, the rest not read (name a subfolder)")
    return out


def _state(path: Path) -> dict | None:
    try:
        stat = path.stat()
        return {"size": stat.st_size, "mtime": stat.st_mtime_ns, "sha256": sha256(path)}
    except OSError:
        return None


def _snap_folder(folder: Path, index: int, home: Path, keep: int, sink) -> tuple[dict, list[str]]:
    notes: list[str] = []
    files, kept = {}, home / "files" / str(index)
    for rel, path in _files(folder, notes).items():
        state = _state(path)
        if state is None:
            notes.append(f"{path}: not read (in use or no access)")
            continue
        if state["size"] <= keep:
            copy = kept / rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(path, copy)
                state["kept"] = True
            except OSError:
                notes.append(f"{path}: not copied (in use); its changed bytes cannot be shown")
        files[rel] = state
    tell(sink, f"Snapshot: {len(files):,} file(s) under {folder}", "changes")
    return files, notes


def snap(
    workspace: Path, name: str, folders: list[Path], keys: list[str], sink=None, keep_mb=KEEP_MB
) -> dict:
    """Record the state of `folders` and registry `keys` as snapshot `name`."""
    if not folders and not keys:
        raise ViwoError("invalid_request", "name at least one folder or registry key to watch")
    missing = [str(f) for f in folders if not f.is_dir()]
    if missing:
        raise ViwoError("not_found", f"folder not found: {missing[0]}")
    home = _home(workspace, name)
    shutil.rmtree(home, ignore_errors=True)  # a snapshot taken again replaces the old one
    home.mkdir(parents=True)
    record = {
        "name": name,
        "taken": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "keepMb": keep_mb,
        "folders": [],
        "keys": [],
        "notes": [],
    }
    for index, folder in enumerate(folders):
        files, notes = _snap_folder(folder.resolve(), index, home, keep_mb << 20, sink)
        record["folders"].append({"path": str(folder.resolve()), "files": files})
        record["notes"] += notes
    for key in keys:
        values, notes = registry.read(key)
        record["keys"].append({"key": key, "values": values})
        record["notes"] += notes
        tell(sink, f"Snapshot: {len(values):,} value(s) under {key}", "changes")
    write_atomic(home / "snapshot.json", json.dumps(record))
    counts = {
        "files": sum(len(f["files"]) for f in record["folders"]),
        "values": sum(len(k["values"]) for k in record["keys"]),
    }
    return {
        "name": name,
        "taken": record["taken"],
        "snapshot": str(home),
        **counts,
        "warnings": record["notes"],
    }


def ranges(old: bytes, new: bytes) -> tuple[list[dict], bool]:
    """(the byte ranges that differ, as patch entries' offset/original/patched; capped?). A
    length change shows as one range from the first difference to the end."""
    if len(old) != len(new):
        start = next(
            (i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new))
        )
        tail = {
            "offset": start,
            "original": old[start : start + 64].hex(" "),
            "patched": new[start : start + 64].hex(" "),
        }
        return [{**tail, "resized": [len(old), len(new)]}], False
    out, start, last = [], None, 0
    for i in (i for i in range(len(old)) if old[i] != new[i]):
        if start is not None and i - last > GAP:
            out.append(
                {
                    "offset": start,
                    "original": old[start : last + 1].hex(" "),
                    "patched": new[start : last + 1].hex(" "),
                }
            )
            start = None
            if len(out) >= RANGES:
                return out, True
        start, last = (i if start is None else start), i
    if start is not None:
        out.append(
            {
                "offset": start,
                "original": old[start : last + 1].hex(" "),
                "patched": new[start : last + 1].hex(" "),
            }
        )
    return out, False


def lines(old: bytes, new: bytes) -> list[str]:
    """The changed lines of a text file (`-` what was there, `+` what is there now); [] for a
    file that is not text. A settings file reads better this way than as bytes."""
    if b"\0" in old or b"\0" in new or max(len(old), len(new)) > TEXT:
        return []
    try:
        before, after = old.decode("utf-8").splitlines(), new.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return []
    marks = difflib.unified_diff(before, after, n=0, lineterm="")
    return [m for m in marks if m[:1] in "+-" and m[:3] not in ("+++", "---")][:LINES]


def _diff_folder(entry: dict, index: int, home: Path, notes: list[str]) -> list[dict]:
    folder, before, rows = Path(entry["path"]), entry["files"], []
    now = {rel: _state(path) for rel, path in _files(folder, notes).items()}
    for rel in sorted(before.keys() | now.keys()):
        old, new = before.get(rel), now.get(rel)
        if old and new and old["sha256"] == new["sha256"]:
            continue
        row = {
            "folder": str(folder),
            "file": rel,
            "what": "added" if not old else "removed" if not new else "changed",
        }
        if old and new:
            row["size"] = [old["size"], new["size"]]
            kept = home / "files" / str(index) / rel
            if old.get("kept") and kept.is_file():
                was, now_is = kept.read_bytes(), (folder / rel).read_bytes()
                row["ranges"], capped = ranges(was, now_is)
                row["lines"] = lines(was, now_is)
                if capped:
                    notes.append(f"{rel}: more than {RANGES} changed ranges, the rest not listed")
            else:
                row["why"] = NOT_KEPT
        rows.append(row)
    return rows


def diff(workspace: Path, name: str, sink=None) -> dict:
    """What is different now from snapshot `name`; saved beside it."""
    home = _home(workspace, name)
    record = read_json(home / "snapshot.json", {})
    if not record:
        raise ViwoError(
            "not_found", f"no snapshot named {name} in {workspace}", hint="take it first"
        )
    notes: list[str] = []
    files = [
        row
        for i, entry in enumerate(record["folders"])
        for row in _diff_folder(entry, i, home, notes)
    ]
    values = []
    for entry in record["keys"]:
        after, more = registry.read(entry["key"])
        notes += more
        values += [
            {"key": entry["key"], **row} for row in registry.difference(entry["values"], after)
        ]
    report = {
        "name": name,
        "taken": record["taken"],
        "files": files,
        "values": values,
        "warnings": notes,
    }
    out = home / f"diff-{time.strftime('%Y%m%d-%H%M%S')}.json"
    write_atomic(out, json.dumps(report, indent=1))
    tell(
        sink,
        f"Changes since {record['taken']}: {len(files)} file(s), {len(values)} registry value(s)",
        "changes",
    )
    return {**report, "saved": str(out)}


def names(workspace: Path) -> list[dict]:
    """The snapshots a workspace holds."""
    out = []
    for folder in sorted((workspace / AREA).glob("*")) if (workspace / AREA).is_dir() else ():
        record = read_json(folder / "snapshot.json", {})
        if record:
            where = [f["path"] for f in record["folders"]] + [k["key"] for k in record["keys"]]
            out.append({"name": record["name"], "taken": record["taken"], "where": where})
    return out
