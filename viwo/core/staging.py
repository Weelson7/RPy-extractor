"""Staging folders under the temp root (`viwo-<job>-*`, doc 9.2 `[server] temp`). Each belongs to
the process that made it and is removed when its run ends. A run that was killed leaves its own
behind (gigabytes, for a large game), so every new staging folder first clears the ones whose
owner is gone, and says which (owner's rule: never silent). The owner is a process id in a file
beside the folder (`<folder>.owner`: nothing is added to what a tool finds inside); a folder with
none (made before owners were recorded) counts as left behind once it has not changed for an
hour."""

import os
import shutil
import tempfile
import time
from pathlib import Path

from viwo.contracts.paths import link_like
from viwo.os import pid_alive

from .steps import tell

OWNER = ".owner"
GRACE = 3600.0  # seconds without a change before an unowned folder counts as left behind


def _record(folder: Path) -> Path:
    return folder.with_name(folder.name + OWNER)


def own(folder: Path) -> Path:
    """Record this process as the owner of a staging folder it has just made."""
    _record(folder).write_text(str(os.getpid()), encoding="ascii")
    return folder


def drop(folder: Path) -> None:
    """A run's own staging folder at its end, with its owner record."""
    shutil.rmtree(folder, ignore_errors=True)
    _record(folder).unlink(missing_ok=True)


def _owner(folder: Path) -> int:
    try:
        return int(_record(folder).read_text(encoding="ascii").strip() or 0)
    except (OSError, ValueError):
        return 0


def left_behind(folder: Path) -> bool:
    """Whether no running process owns this staging folder."""
    if (pid := _owner(folder)) > 0:
        return pid != os.getpid() and not pid_alive(pid)
    try:
        return time.time() - folder.stat().st_mtime > GRACE
    except OSError:
        return False


def _megabytes(folder: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total >> 20


def sweep(temp_root: Path, sink=None) -> list[str]:
    """Remove the staging folders stopped runs left; the names removed (each one is said)."""
    removed = []
    for folder in sorted(temp_root.glob("viwo-*")) if temp_root.is_dir() else ():
        if (
            folder.name.endswith(OWNER)
            and not folder.with_name(folder.name[: -len(OWNER)]).exists()
        ):
            folder.unlink(missing_ok=True)  # the record of a folder its run removed
        if not folder.is_dir() or link_like(folder) or not left_behind(folder):
            continue
        size = _megabytes(folder)
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():  # a file still held open: said, tried again by the next run
            tell(
                sink,
                f"A stopped run's staging folder could not be removed: {folder}",
                "prepare",
                "warn",
            )
            continue
        _record(folder).unlink(missing_ok=True)
        removed.append(folder.name)
        tell(
            sink,
            f"Removed the staging folder a stopped run left: {folder.name} ({size:,} MB)",
            "prepare",
        )
    return removed


def make(temp_root: Path, prefix: str, sink=None) -> Path:
    """A new staging folder owned by this process, after clearing the ones left behind."""
    temp_root.mkdir(parents=True, exist_ok=True)
    sweep(temp_root, sink)
    return own(Path(tempfile.mkdtemp(prefix=prefix, dir=temp_root)))
