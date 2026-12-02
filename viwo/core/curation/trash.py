"""One workspace trash (doc 4.3, fixes v1 F9/F18).

.trash/groups/<ext>[_N]/   whole extension groups (TRASH, KEEP ONLY SELECTED)
.trash/items/<rel path>    single files, each under its own workspace path: SORT, CLEANUP (its
                           journal can undo them too) and the merger's "trash after build"
anything else              loose files (the flat `.trash/merger/` of earlier versions): counted
                           under the group of their type, restored where provenance still says
                           they were, else to `<type>/<name>`

Every file under `.trash` counts under one group key, and RESTORE and DELETE of that key take
all of it, CLEAR TRASH all of the trash: what the status counts is what is on disk.
"""

import re
import shutil
from collections import Counter
from pathlib import Path, PurePosixPath

from viwo.contracts import workspace as ws
from viwo.contracts.workspace import count_files

from .. import provenance
from ..sanitizer_journal import in_trash, release


def area(workspace: Path, name: str) -> Path:
    return workspace / ws.TRASH_DIR / name


def _base(name: str) -> str:
    match = re.fullmatch(r"(.+)_\d+", name)
    return match.group(1) if match else name


def _key(path: Path) -> str:
    """The group a loose trashed file counts under: its type's folder name."""
    return ws.ext_folder(ws.ext_of(path))


def kept(workspace: Path) -> dict[str, int]:
    out = {}
    if workspace.is_dir():
        for item in workspace.iterdir():
            if item.is_dir() and not ws.is_reserved(item.name) and (n := count_files(item)):
                out[item.name] = n
    return dict(sorted(out.items()))


def _loose(workspace: Path) -> list[Path]:
    """Every trashed file outside a group version and outside the item area."""
    root, out = workspace / ws.TRASH_DIR, []
    for entry in sorted(root.iterdir()) if root.is_dir() else ():
        if entry.name == "items" and entry.is_dir():
            continue
        if entry.name == "groups" and entry.is_dir():
            out += sorted(p for p in entry.iterdir() if p.is_file())
        elif entry.is_dir():
            out += sorted(p for p in entry.rglob("*") if p.is_file())
        else:
            out.append(entry)
    return out


def trashed(workspace: Path) -> dict[str, int]:
    out: Counter = Counter()
    groups, items = area(workspace, "groups"), area(workspace, "items")
    for item in sorted(groups.iterdir()) if groups.is_dir() else ():
        out[_base(item.name)] += count_files(item) if item.is_dir() else 0
    for item in sorted(items.iterdir()) if items.is_dir() else ():
        out[item.name] += count_files(item) if item.is_dir() else 1
    out.update(_key(p) for p in _loose(workspace))
    return dict(sorted((k, v) for k, v in out.items() if v))


def undoable(workspace: Path) -> int:
    """Trashed files a CLEANUP UNDO would still bring back (they are counted as trash too)."""
    paths = (ws.member_path(workspace, rel) for rel in in_trash(workspace))
    return sum(1 for p in paths if p is not None and p.is_file())


def summary(workspace: Path) -> dict:
    k, t = kept(workspace), trashed(workspace)
    return {
        "kept": k,
        "trashed": t,
        "totalKept": sum(k.values()),
        "totalTrashed": sum(t.values()),
        "cleanupUndo": undoable(workspace),
    }


def all_extensions(workspace: Path) -> list[str]:
    return sorted(set(kept(workspace)) | set(trashed(workspace)))


def _group_versions(workspace: Path, ext: str) -> list[Path]:
    folder = area(workspace, "groups")
    if not folder.is_dir():
        return []
    pattern = re.compile(rf"{re.escape(ext)}(_\d+)?")  # exact name, not a prefix (F18)
    found = [p for p in folder.iterdir() if p.is_dir() and pattern.fullmatch(p.name)]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def group_name(ext: str) -> bool:
    """A group is one plain top-level folder name: no separators, drives or dot names."""
    return bool(ext) and not ws.is_reserved(ext) and Path(ext).name == ext and "\\" not in ext


def trash_group(workspace: Path, ext: str) -> tuple[bool, str]:
    if not group_name(ext):
        return False, f"Invalid group name: {ext!r}"
    source = workspace / ext
    if not source.is_dir():
        return False, f"Folder does not exist: {source}"
    dest = area(workspace, "groups")
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / ext
    index = 1
    while target.exists():
        target, index = dest / f"{ext}_{index}", index + 1
    count = count_files(source)
    shutil.move(str(source), str(target))
    return True, f"Moved {ext} to trash as {target.name} ({count} files)"


def _items(workspace: Path, ext: str) -> list[Path]:
    """The group's files trashed one by one (`.trash/items/<ext>/...`; a file trashed from
    the workspace's top level is `.trash/items/<name>`)."""
    path = area(workspace, "items") / ext
    if path.is_file():
        return [path]
    return sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else []


def _taken(workspace: Path, ext: str) -> tuple[list[Path], list[Path], list[Path]]:
    """Everything the trash counts under one key: group versions, items, loose files."""
    loose = [p for p in _loose(workspace) if _key(p) == ext]
    return _group_versions(workspace, ext), _items(workspace, ext), loose


def _restore_items(workspace: Path, ext: str, items: list[Path]) -> None:
    """Each item back to its own place (its provenance entry follows, as in SORT's undo)."""
    base = area(workspace, "items")
    for src in items:
        dest = ws.next_free(workspace / src.relative_to(base))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        provenance.moved(workspace, src, dest)
    shutil.rmtree(base / ext, ignore_errors=True)  # only the emptied folders are left there


def _homes(workspace: Path, files: list[Path]) -> dict[Path, Path]:
    """Where loose files came from, when provenance names exactly one missing file of that
    name in that group (the flat merger area of earlier versions left provenance as it was)."""
    wanted, found = {(_key(p), p.name) for p in files}, {}
    for entry in provenance.entries(workspace):
        rel = PurePosixPath(str(entry.get("path", "")))
        key = (rel.parts[0] if rel.parts else "", rel.name)
        home = ws.member_path(workspace, rel.as_posix()) if key in wanted else None
        if home is not None and not home.exists():
            found.setdefault(key, []).append(home)
    homes = {p: found.get((_key(p), p.name), []) for p in files}
    return {p: places[0] for p, places in homes.items() if len(places) == 1}


def _restore_loose(workspace: Path, files: list[Path]) -> None:
    homes = _homes(workspace, files)
    for src in files:
        dest = ws.next_free(homes.get(src) or workspace / _key(src) / src.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        provenance.moved(workspace, src, dest)


def _cleanup(workspace: Path, files: list[Path]) -> dict[str, str]:
    """The files among these that a cleanup journal still holds: trash path -> plan id."""
    held = in_trash(workspace)
    rels = {provenance.relative(workspace, p) for p in files} if held else set()
    return {rel: plan for rel, plan in held.items() if rel in rels}


def _released(workspace: Path, held: dict[str, str]) -> list[str]:
    """Files a cleanup trashed left the trash here: its journal lets them go, and that is said."""
    if not held:
        return []
    release(workspace, set(held))
    plans = ", ".join(sorted(set(held.values())))
    return [f"{len(held)} of them were trashed by CLEANUP {plans}: its UNDO no longer lists them"]


def restore_group(workspace: Path, ext: str) -> tuple[bool, str]:
    """The newest trashed version of the group and every single or loose file of its type."""
    if not group_name(ext):
        return False, f"Invalid group name: {ext!r}"
    versions, items, loose = _taken(workspace, ext)
    if not (versions or items or loose):
        return False, f"Nothing of {ext} in the trash"
    held, said = _cleanup(workspace, items + loose), []
    if versions:
        target = ws.next_free(workspace / ext)  # a kept group of that name: <ext>__N
        shutil.move(str(versions[0]), str(target))
        said.append(f"Restored {versions[0].name} from trash as {target.name}")
    if items:
        _restore_items(workspace, ext, items)
        said.append(f"restored {len(items)} file(s) trashed one by one, each to its own place")
    if loose:
        _restore_loose(workspace, loose)
        said.append(f"restored {len(loose)} loose trashed file(s) of that type")
    return True, "; ".join(said + _released(workspace, held))


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def delete_group(workspace: Path, ext: str) -> tuple[bool, str]:
    """Every trashed version of the group and every single or loose file of its type."""
    if not group_name(ext):
        return False, f"Invalid group name: {ext!r}"
    versions, items, loose = _taken(workspace, ext)
    if not (versions or items or loose):
        return False, f"Nothing of {ext} in the trash"
    held = _cleanup(workspace, items + loose)
    count = sum(count_files(v) for v in versions) + len(items) + len(loose)  # first (v1 F9)
    for path in [*versions, area(workspace, "items") / ext, *loose]:
        _remove(path)
    said = [f"Permanently deleted the trashed {ext} ({count} files)"]
    return True, "; ".join(said + _released(workspace, held))


def clear(workspace: Path) -> tuple[int, list[str]]:
    """The whole trash, every area; returns the files deleted and the lines that say so."""
    root = workspace / ws.TRASH_DIR
    if not root.is_dir():
        return 0, ["Trash is empty (no trash directory)"]
    counts = trashed(workspace)
    held = {r: p for r, p in in_trash(workspace).items() if (root.parent / r).is_file()}
    shutil.rmtree(root)
    total = sum(counts.values())
    lines = [f"  - {key} ({n} files)" for key, n in counts.items()]
    return total, [f"[CLEAR] Deleted {total} file(s):", *lines, *_released(workspace, held)]


def trash_files(workspace: Path, files: list[Path]) -> int:
    """Files of the workspace into the item trash, each under its own path (the merger's
    "trash after build"): counted, restored and deleted like the files SORT trashed."""
    root, moves = workspace.resolve(), {}
    for src in files:
        if src.is_file():  # a file the timeline repeats is moved once
            rel = src.resolve().relative_to(root)
            dest = ws.next_free(area(workspace, "items").joinpath(*rel.parts))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            moves[rel.as_posix()] = provenance.relative(workspace, dest)
    provenance.rewrite(workspace, moves)
    return len(moves)
