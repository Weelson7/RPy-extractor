"""Finding a tool by name without asking the file system once per folder and extension: a
folder's names are listed once and kept while the folder's own modification time stands.

A boot looks some 70 tools up in every PATH folder, under every extension; asking the file
system for each of those (~35,000 calls) was most of ViWo's start. A folder's modification time
changes when a name is added or removed, so one look at it says whether the listing still holds.
File times are coarse (a clock tick, 2 s on FAT): a folder that changed within SETTLE of being
listed is listed again every time, so a file written a moment after a listing is never missed.
"""

import os
import shutil
import time

SETTLE = 3.0  # seconds a folder must have been quiet for its listing to be kept
BURST = 0.05  # seconds a kept listing answers without a look at the folder: one boot's lookups
_listings: dict[str, tuple[int, frozenset[str], float]] = {}


def names_in(folder: str) -> frozenset[str]:
    """The names in a folder, in the OS's own case rule; empty for no such folder."""
    kept, now = _listings.get(folder), time.monotonic()
    if kept is not None and now - kept[2] < BURST:
        return kept[1]
    try:
        changed = os.stat(folder).st_mtime_ns
    except OSError:
        changed = -1
    if kept is not None and kept[0] == changed:
        _listings[folder] = (changed, kept[1], now)
        return kept[1]
    if changed < 0:  # no such folder (a stale PATH entry, a tool not installed)
        return frozenset()
    try:
        with os.scandir(folder) as rows:
            found = frozenset(os.path.normcase(row.name) for row in rows)
    except OSError:
        found = frozenset()
    if time.time() - changed / 1e9 > SETTLE:
        _listings[folder] = (changed, found, now)
    else:  # it changed just now: listed again next time
        _listings.pop(folder, None)
    return found


def which(name: str) -> str | None:
    """`shutil.which`, asked only about the PATH folders that hold a file of that name."""
    if os.path.dirname(name):
        return shutil.which(name)
    exts = os.environ.get("PATHEXT", "").split(os.pathsep) if os.name == "nt" else []
    wanted = {os.path.normcase(name + ext) for ext in ("", *exts)}
    folders = [os.curdir] if os.name == "nt" else []  # Windows looks here first
    folders += [f for f in os.environ.get("PATH", "").split(os.pathsep) if f]
    holding = [f for f in folders if not wanted.isdisjoint(names_in(f))]
    return shutil.which(name, path=os.pathsep.join(holding)) if holding else None
