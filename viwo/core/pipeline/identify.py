"""Identify containers for unarchive slots: custom identifiers, suffixes, magic (doc 8.4)."""

from pathlib import Path
from typing import Iterable

from viwo.contracts.slots import SNIFF_BYTES, Match, SlotDefinition

from .probe import ends


def identify(path: Path, slots: Iterable[SlotDefinition]) -> Match | None:
    """Custom identifiers, then the longest suffix, then magic bytes, then the fallback
    identifiers (a QuickBMS script never takes a format a reader already claims)."""
    candidates = [s for s in slots if s.family == "unarchive"]
    head, tail = ends(path, SNIFF_BYTES)  # read once, whatever the number of identifiers
    first = _identified(path, (head, tail), [s for s in candidates if not s.fallback])
    found = first or _by_name_or_magic(path, head, candidates)
    return found or _identified(path, (head, tail), [s for s in candidates if s.fallback])


def _identified(path: Path, read: tuple[bytes, bytes], slots) -> Match | None:
    for slot in slots:
        if slot.identify is not None:
            try:  # an identifier may reopen the file: a lock or an antivirus hold surfaces here
                found = slot.identify(path, *read)
            except OSError:  # unidentified; the collect step names the file as unreadable
                continue
            if found is not None:
                return found
    return None


def _by_name_or_magic(path: Path, head: bytes, candidates) -> Match | None:
    name = path.name.lower()
    best, best_len = None, 0
    for slot in candidates:
        for suffix in slot.suffixes:
            if name.endswith(suffix) and len(suffix) > best_len:
                best, best_len = slot, len(suffix)
    if best is not None:
        return Match(best.slot_id, path)
    for slot in candidates:  # doc 2.5: no suffix claimed it, so the head bytes decide
        if any(head.startswith(magic) for magic in slot.magic):
            return Match(slot.slot_id, path)
    return None


def carve(match: Match, scratch: Path) -> Path:
    """Copy an embedded chunk (offset/size) into its own file for unpacking."""
    if not match.embedded:
        return match.path
    scratch.mkdir(parents=True, exist_ok=True)
    out = scratch / f"carved_{match.path.name}_{match.offset}.bin"
    with open(match.path, "rb") as src, open(out, "wb") as dst:
        copy_range(src, dst, match.offset, match.size if match.size is not None else -1)
    return out


def copy_range(src, dst, offset: int, size: int) -> None:
    """`size` bytes of src from `offset` into dst (negative: to its end), at most a megabyte at
    a time (256 KB when the size is not known: see collect.READ)."""
    src.seek(offset)
    while size != 0:
        chunk = src.read(1 << 18 if size < 0 else min(1 << 20, size))
        if not chunk:
            break
        dst.write(chunk)
        size = -1 if size < 0 else size - len(chunk)
