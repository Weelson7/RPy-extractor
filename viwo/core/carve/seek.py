"""Searches that are quick and let the rest of ViWo run. `mmap.find` holds the interpreter for
the length of one call and walks the file byte by byte: on a large file that was a gigabyte at
a time, once per signature, so carving it took a pass per signature and the server stopped
answering for seconds (a cancel waited too). Here a file is read window by window; one copy of
a window serves every needle, and `bytes.find` on it is several times faster."""

STEP = 4 << 20  # bytes one window covers: each hold of the interpreter lasts a millisecond


def find(m, needle: bytes, pos: int = 0, end: int | None = None) -> int:
    """`m.find(needle, pos, end)`: the first place at or after `pos` where the whole needle
    lies before `end`, or -1."""
    end = len(m) if end is None else end
    reach = len(needle) - 1
    while pos < end:
        hit = m[pos : min(end, pos + STEP + reach)].find(needle)
        if hit >= 0:
            return pos + hit
        pos += STEP
    return -1


def find_all(m, needles, end: int, limit: int, cancel=None) -> dict[bytes, list[int]]:
    """Every place each needle starts before `end` (its whole length before `end`), in order,
    at most `limit` per needle; a cancel stops at the next window."""
    found: dict[bytes, list[int]] = {needle: [] for needle in needles}
    reach = max((len(needle) for needle in found), default=1) - 1
    for base in range(0, end, STEP):
        if cancel is not None and cancel.cancelled:
            break
        window = m[base : min(end, base + STEP + reach)]
        for needle, hits in found.items():
            stop = STEP + len(needle) - 1  # starts inside this window's own STEP bytes
            pos = window.find(needle, 0, stop) if len(hits) < limit else -1
            while pos >= 0 and len(hits) < limit:
                hits.append(base + pos)
                pos = window.find(needle, pos + 1, stop)
    return found
