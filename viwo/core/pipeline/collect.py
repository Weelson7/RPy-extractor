"""COLLECT (doc 3.1): copy from the game folder, move from staging, dedupe, provenance."""

import hashlib
import os
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from viwo.contracts import workspace as ws

from .pool import each
from .ticker import Ticker

SKIP_DIRS = {".git", ".venv", "__pycache__"}


@dataclass
class Source:
    root: Path
    move: bool  # False: copy (game folder is read-only); True: move (staging)
    origin: str  # label prefix for provenance
    exclude: frozenset[str] = frozenset()  # suffixes / names already decoded by an exporter
    kind: str = "derived"  # loose | member | export | derived (round trip, doc 18)
    container: str = ""  # game-relative container of "member" files
    prefix: str = ""  # game-relative root of "loose" files
    mapped: dict = field(default_factory=dict)  # export rel -> [container, member, plugin]
    renamed: dict = field(default_factory=dict)  # rel altered for Windows -> original member


@dataclass
class CollectReport:
    scanned: int = 0
    by_ext: Counter = field(default_factory=Counter)
    skipped_by_ext: Counter = field(default_factory=Counter)
    provenance: list[dict] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)  # the OS refused them (antivirus, lock)
    warnings: list[str] = field(default_factory=list)  # e.g. files no decoder could read

    @property
    def collected(self) -> int:
        return sum(self.by_ext.values())


READ = 1 << 18  # bytes asked per read. Python sets the whole size aside for each call: asking
# a megabyte of a small file costs ten times a fitting read (8 MB: sixty times), and a workspace
# is thousands of small files. 256 KB costs nothing extra and is hashed outside the lock.


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(READ):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class _Known:
    """What a run knows of the workspace without asking the file system again: the group
    folders it made, and the size and hash of each file it placed or compared with. A game is
    thousands of small files, many of them copies of one another (Freedoom: 2,587 of 6,679):
    a folder made per file, a size asked after each move and a file hashed again for each of
    its copies were a third of the collection."""

    made: set = field(default_factory=set)
    files: dict = field(default_factory=dict)  # str(path) -> (sha256 or None, size)
    names: dict = field(default_factory=dict)  # group folder -> the names in it (as the OS
    # compares them): listed once, then kept up as files land. Windows only (see _there).


def _there(candidate: Path, known: _Known) -> bool:
    """Whether the workspace already holds a file of that name. On Windows from the folder's
    listing (the run holds the workspace's lock: nothing else writes there); elsewhere the file
    system is asked each time, since only it knows whether it tells `A.png` from `a.png`."""
    if os.name != "nt":
        return candidate.exists()
    folder = candidate.parent
    if folder not in known.names:
        try:
            known.names[folder] = {os.path.normcase(name) for name in os.listdir(folder)}
        except OSError:
            known.names[folder] = set()
    return os.path.normcase(candidate.name) in known.names[folder]


def _links(folder: str) -> set[str]:
    """The names in a folder that are links: one listing, not one question per file."""
    try:
        with os.scandir(folder) as rows:
            return {row.name for row in rows if row.is_symlink()}
    except OSError:
        return set()


def _walk(root: Path, skip: set[str], avoid: Path):
    for dirpath, dirnames, filenames in ws.walk(root):  # junctions are not walked into
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in skip and (here / d).resolve() != avoid)
        links = _links(dirpath) if filenames else set()
        for name in sorted(filenames):  # links are never followed: they could point outside
            if name not in (ws.MARKER, ws.EXPORT_MAP, ws.NAMES_FILE) and name not in links:
                yield here / name


def _place(src: Path, folder: Path, found: tuple[str, int], known: _Known) -> tuple[Path, bool]:
    """(target path, True when an identical file (hash + size) is already there). What a file
    already there holds is read once per run, however many copies of it arrive."""
    candidate, index = folder / src.name, 1
    while _there(candidate, known):
        key = str(candidate)
        digest, size = known.files.get(key) or (None, candidate.stat().st_size)
        if size == found[1] and digest is None:
            digest = sha256(candidate)
        known.files[key] = (digest, size)
        if (digest, size) == found:
            return candidate, True
        candidate = folder / ws.COLLISION.format(stem=src.stem, index=index, suffix=src.suffix)
        index += 1
    return candidate, False


def collect(
    sources: list[Source],
    workspace: Path,
    selected: frozenset[str] | None,
    skip: set[str],
    cancel,
    say=None,
) -> CollectReport:
    """say(message), when given, receives a throttled 'Collected N files' progress line."""
    report = CollectReport()
    avoid = workspace.resolve()
    todo = []  # counted first, so the progress bar has a real total
    for source in sources:
        for src in _walk(source.root, SKIP_DIRS | skip, avoid):
            if cancel.cancelled:
                return report
            todo.append((source, src))
    if say is not None:
        say(f"Collecting {len(todo):,} files from {len(sources)} source folder(s)")
    picked = []  # (source, file, its group folder): what the filters leave
    for source, src in todo:
        if src.suffix.lower() in source.exclude or src.name.lower() in source.exclude:
            continue
        ext = ws.ext_of(src)
        if selected is not None and ext not in selected:
            report.skipped_by_ext[ws.ext_folder(ext)] += 1
            continue
        picked.append((source, src, workspace / ws.ext_folder(ext)))
    ticker, known = Ticker(say, "Scanned files:", total=len(todo)), _Known()
    ticker.done = report.scanned = len(todo) - len(picked)
    # hashed several at once (the slow part); placed one at a time, in order: one writer
    for (source, src, folder), digest in zip(picked, each(_digest, picked, cancel)):
        report.scanned += 1
        ticker.tick(note=f"{report.collected:,} collected")
        _take(src, digest, folder, source, (report, known))
    return report


def _digest(item) -> tuple[str, int] | OSError:
    """(sha256, size) of one picked file, on the pool."""
    try:
        return sha256(item[1]), item[1].stat().st_size
    except OSError as exc:  # refused or gone: named by _take, never a crash
        return exc


def _take(src: Path, digest, folder: Path, source: Source, state: tuple) -> None:
    """Collect one file; a source the OS refuses or that vanishes (an antivirus hold or a
    quarantine, also one that starts between its hash and its copy) is a named warning, never
    a crash. Workspace-side errors still raise."""
    report = state[0]
    if isinstance(digest, OSError):
        report.unreadable.append(f"{src.name} ({digest.strerror or digest.errno})")
        return
    try:
        _collect_one(src, digest, folder, source, state)
    except FileNotFoundError:
        if src.exists():
            raise
        report.unreadable.append(f"{src.name} (removed while collecting, e.g. by an antivirus)")
    except OSError as exc:
        if _readable(src):  # the source reads: the workspace refused, which stops the run
            raise
        report.unreadable.append(f"{src.name} ({exc.strerror or exc.errno}, held while copied)")


def _readable(src: Path) -> bool:
    """Whether the source opens for reading now (Windows names neither file of a copy that
    fails, so the side that refused is found by asking)."""
    try:
        with open(src, "rb"):
            return True
    except OSError:
        return False


def _transfer(src: Path, target: Path, move: bool, digest: str) -> None:
    """Copy or move one file. A move whose copy landed whole while the staging original stays
    held is done (staging goes with the run); any other failure leaves no partial copy."""
    try:
        _moved(src, target) if move else shutil.copy2(str(src), str(target))
    except OSError:
        if move and target.is_file() and sha256(target) == digest:
            return
        target.unlink(missing_ok=True)  # a free name _place chose: only this copy's bytes
        raise


def _moved(src: Path, target: Path) -> None:
    """A rename; `shutil.move` (which asks about the target first, then copies when the two
    are on different volumes) only when the rename is refused."""
    try:
        os.rename(src, target)
    except OSError:
        shutil.move(str(src), str(target))


def _where(source: Source, rel: str) -> dict:
    """Round-trip fields: what kind of file this is and where it would be written back."""
    if rel in source.mapped:
        container, member, plugin = source.mapped[rel]
        return {"kind": "exported", "container": container, "member": member, "plugin": plugin}
    member = source.renamed.get(rel, rel)  # the archive's own name, not the altered one
    member = f"{source.prefix}/{member}".lstrip("/") if source.kind == "loose" else member
    return {"kind": source.kind, "container": source.container, "member": member}


def _collect_one(src: Path, found: tuple, folder: Path, source: Source, state: tuple) -> None:
    (report, known), digest = state, found[0]
    if folder not in known.made:
        folder.mkdir(parents=True, exist_ok=True)
        known.made.add(folder)
    target, duplicate = _place(src, folder, found, known)
    if not duplicate:
        _transfer(src, target, source.move, digest)
        known.files[str(target)] = found
        known.names.get(folder, set()).add(os.path.normcase(target.name))
        report.by_ext[folder.name] += 1
    rel = src.relative_to(source.root).as_posix()  # duplicates still get provenance (round trip)
    report.provenance.append(
        {
            "path": f"{folder.name}/{target.name}",
            "origin": f"{source.origin}:{rel}",
            "sha256": digest,
            "size": found[1],
            **_where(source, rel),
        }
    )
