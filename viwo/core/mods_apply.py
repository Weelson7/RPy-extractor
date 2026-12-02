"""Applying mods (doc 16.2b T2). The whole list is checked against the folder the run starts from
before anything is written: a mod that cannot follow that version stops the run there, with no
copy made or changed. Then the mods are written in load order. When an earlier mod of the same
run has already changed a file, the later one (it declared `after`, or `conflicts` would have
refused the pair) is laid over it: its AOB patches at the offsets found in the starting folder,
so the bytes both mods write end as the later one's and every other change of the earlier one
stays; a mod with no patches for that file replaces the file. So a run either applies every mod
or names, before it writes, the one that does not fit."""

import zipfile
from pathlib import Path

from viwo.contracts import workspace as ws
from viwo.contracts.errors import ViwoError

from . import mods as m
from . import patchsets
from .roundtrip import MARKER, prepare_copy

Located = dict[str, list[tuple[dict, dict]]]  # file -> (patch, where it sits in the start folder)


def preflight(base: Path, mods: list[Path]) -> dict[Path, Located]:
    """Every mod against `base`, nothing written: the patches of each located there."""
    plans: dict[Path, Located] = {}
    for mod in mods:
        report = m.check(base, mod)
        bad = [r["path"] for r in report["files"] if r["state"] == "differs"]
        unsafe = [r["path"] for r in report["files"] if ws.member_path(base, r["path"]) is None]
        if unsafe:
            raise ViwoError("refused", f"unsafe path in the mod: {unsafe[0]}")
        if bad:
            raise ViwoError(
                "failed",
                f"{report['name']} was made for another version: " + ", ".join(bad[:5]),
                hint="nothing was written",
            )
        patched = m._patched_files(mod, m.read_manifest(mod))
        plans[mod] = {
            path: [(p, patchsets.locate(base, p)) for p in patches]
            for path, patches in patched.items()
        }
    return plans


def _patch(copy: Path, path: str, pairs: list[tuple[dict, dict]]) -> None:
    """Each AOB patch is already there, or written and read back: where it resolves in the copy,
    else where it sat in the starting folder (an earlier mod of this run changed those bytes)."""
    for patch, at_start in pairs:
        found = patchsets.locate(copy, patch)
        if found["status"] == "already":
            continue
        if found["status"] != "ready":
            found = at_start
        if found.get("offset") is None or "new" not in found:
            why = found.get("reason") or "it has no place in this version"
            raise ViwoError("failed", f"{path}: a patch of the mod did not apply ({why})")
        if not patchsets.write(copy, patch, found):
            raise ViwoError("failed", f"{path}: the written bytes did not read back")


def _apply_one(mod: Path, copy: Path, located: Located) -> dict:
    report = m.check(copy, mod)
    with zipfile.ZipFile(mod) as archive:
        for row in report["files"]:
            target = ws.member_path(copy, row["path"])
            if target is None:
                raise ViwoError("refused", f"unsafe path in the mod: {row['path']}")
            pairs = located.get(row["path"], [])
            if row["state"] == "differs":  # an earlier mod of this run wrote this file
                row["state"] = "over"
            if row["state"] in ("adapts", "over") and pairs:
                _patch(copy, row["path"], pairs)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(f"files/{row['path']}"))
    report["fits"] = True
    return report


def apply_all(rt, game: Path, mods: list[Path], copy: Path, sink=None) -> dict:
    mods = m.order(list(mods))
    if clash := m.conflicts(mods):
        raise ViwoError(
            "refused",
            "mods conflict: " + "; ".join(clash[:5]),
            hint="declare `after` in the mod that should win",
        )
    start = copy if (copy / MARKER).is_dir() else game  # an existing patched copy is stacked on
    plans = preflight(start, mods)
    left = prepare_copy(rt, game, copy, sink, "mod", reuse=True)
    reports = [_apply_one(mod, copy, plans[mod]) for mod in mods]
    return {
        "copy": str(copy),
        "order": [r["name"] for r in reports],
        "mods": reports,
        "applied": sum(len(r["files"]) for r in reports),
        "notCopied": left,  # files the OS refused to copy (also a warn event)
    }
