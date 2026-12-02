"""From words to the instruction (static arm, doc 6.10): the last step between "the connection
limit" and the bytes that hold it. In one executable, which is only read: the strings that hold
the words (UTF-8, UTF-16LE), every place that refers to one of them by address (a pointer stored
in the file, a RIP-relative x64 operand, also through one pointer in between), the instruction
at that place, and the constants in the instructions around it, each as a patch set entry with
its unique AOB signature (doc 18.8). `--at` starts from a file offset instead of words (a search
hit, a global). The address arithmetic is exact and done here; the disassembly is capstone's
(refs_code.py). Reports land in the workspace's `.search/`."""

import json
import mmap
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from viwo.contracts import workspace as ws
from viwo.contracts.errors import ViwoError

from . import refs_code as code
from .carve.seek import find as stepped
from .patch_tools import CAPSTONE
from .pipeline.ticker import clock
from .refs_image import Image, layout
from .search import FOLDER
from .steps import tell
from .workspace import write_atomic

STRINGS, REFS, FOLLOWED, SIGNED, NEAREST = 20, 50, 8, 12, 12
WINDOW = 1 << 16  # positions scanned per step of the RIP-relative search
BACK, SHOWN = 512, 120  # units walked back to a string's start; characters of it shown
ENCODINGS = (("utf-8", 1), ("utf-16-le", 2))
TAILS = (0, 1, 2, 4)  # bytes of a constant after the displacement: `cmp [rip+x], 20`
STAGE = "refs"
NO_REFERENCE = (
    "the words are there but nothing refers to them by address: such a string is reached by an "
    "index or an offset (a name table, as a Qt meta-object's) or is put together at run time"
)
UNREAD = "no instruction read here points at it: data inside code, or a chance match"


@dataclass
class _Run:
    data: object
    image: Image
    ask: code.Ask
    name: str
    sink: object
    md: object
    warnings: list = field(default_factory=list)

    def say(self, message: str, level: str = "info") -> None:
        if level == "warn":
            self.warnings.append(message)
        tell(self.sink, message, STAGE, level)


def find(file: Path, what: dict, ask: code.Ask | None = None, sink=None, save_to=None) -> dict:
    """References to `what` ({"text": words} or {"at": file offset}) in `file`, with the
    constants around each; saved under `save_to` (a workspace) when one is given."""
    began = time.monotonic()
    if not file.is_file() or not file.stat().st_size:
        raise ViwoError("not_found", f"no file to read at {file}", hint="one exe, dll or so")
    with open(file, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as data:
        image = layout(data)
        if image is None:
            why = f"{file.name} is no PE or ELF image: it has no addresses to refer to"
            raise ViwoError("invalid_request", why, hint="`viwo search` finds the text itself")
        run = _Run(data, image, ask or code.Ask(), file.name, sink, code.engine(image))
        _limits(run)
        targets = _targets(run, what)
        for n, target in enumerate(targets, 1):
            run.say(f"References to {target['label']} @ {target['offset']:#x} ({n}/{len(targets)})")
            target["references"] = _references(run, target)
        _sign(run, targets)
    report = _report(run, file, what, targets, time.monotonic() - began)
    return _saved(run, report, save_to)


def _limits(run: _Run) -> None:
    """What this file's kind leaves out, said before anything is searched."""
    image = run.image
    if image.arch not in ("x64", "x86"):
        run.say(
            f"{image.arch} code is not read: only pointers stored in the file are found", "warn"
        )
    elif run.md is None:
        why = "capstone is not installed: references are found but not read as instructions"
        run.say(f"{why} ({CAPSTONE.hint})", "warn")
    elif not image.starts:
        run.say(f"this {image.kind} {image.arch} file lists no functions: each reference is read")
        run.say(f"from up to {code.BACK} bytes before it to {code.AHEAD} bytes after it")


def _targets(run: _Run, what: dict) -> list[dict]:
    if "at" in what:
        rows = [{"offset": int(what["at"]), "label": "the bytes", "exact": True}]
    else:
        rows, cut = strings(run.data, str(what["text"]))
        if cut:
            run.say(f"the words occur more than {STRINGS} times: the first {STRINGS}", "warn")
        run.say(f"{sum(r['whole'] for r in rows)} string(s) hold {what['text']!r}")
    kept = []
    for row in rows:
        row["va"] = run.image.va(row["offset"])
        if row["va"] is None:
            run.say(f"{row['label']} @ {row['offset']:#x} is in no loaded part of the file", "warn")
        else:
            kept.append(row)
    return kept


def strings(data, words: str) -> tuple[list[dict], bool]:
    """Where a string holding `words` (any case) may start, per encoding: code refers to a
    string's first byte, not to the words inside it. `whole` marks the start that reads best."""
    if not words:
        raise ViwoError("invalid_request", "give the words to look for")
    found: dict[int, dict] = {}
    hits = 0
    for name, unit in ENCODINGS:
        for hit in re.finditer(re.escape(words.encode(name)), data, re.I):
            hits += 1
            if hits > STRINGS:
                break
            for n, start in enumerate(_starts(data, hit.start(), unit)):
                row = {"offset": start, "encoding": name, "text": _whole(data, start, name, unit)}
                row |= {"label": json.dumps(row["text"][:60], ensure_ascii=False), "whole": not n}
                found.setdefault(start, row)
    return sorted(found.values(), key=lambda r: r["offset"]), hits > STRINGS


def _starts(data, at: int, unit: int) -> list[int]:
    """The start of the run of plain ASCII before the match, the start of the run of any
    characters before it (a string with other letters in it), and the match itself (a string
    stored without an end mark is referred to exactly where it begins)."""

    def back(ok) -> int:
        pos, low = at, max(0, at - BACK * unit)
        while pos - unit >= low and ok(int.from_bytes(data[pos - unit : pos], "little")):
            pos -= unit
        return pos

    return [back(lambda c: 0x20 <= c < 0x7F), back(lambda c: c >= 0x20 and c != 0x7F), at]


def _whole(data, start: int, name: str, unit: int) -> str:
    raw = bytes(data[start : start + SHOWN * unit])
    ends = (i for i in range(0, len(raw) - unit + 1, unit) if not any(raw[i : i + unit]))
    return raw[: next(ends, len(raw))].decode(name, "replace")


def _references(run: _Run, target: dict) -> list[dict]:
    """Every place that refers to the target, and the code that reads a pointer to it."""
    image, goal = run.image, target["va"]
    direct = _direct(run, goal, TAILS if target.get("exact") else (0,))
    found = [(at, None, goal, sure) for at, sure in direct.items()]
    slots = [at for at in direct if not _is_code(image, at) and image.va(at) is not None]
    for slot in slots[:FOLLOWED]:
        through = _direct(run, image.va(slot), (0,)).items()
        found += [(at, slot, image.va(slot), sure) for at, sure in through]
    if len(found) > REFS:
        run.say(f"{len(found)} references to {target['label']}: the first {REFS}", "warn")
    rows = (_reference(run, *one) for one in found[:REFS])
    return [row for row in rows if row is not None]


def _is_code(image: Image, at: int) -> bool:
    sec = image.section(at)
    return sec is not None and sec.code


def _direct(run: _Run, va: int, tails: tuple) -> dict[int, bool]:
    """File offsets of the bytes that address `va`, each with whether the bytes alone prove it:
    the address as a pointer, and x64 displacements counted from the end of their instruction,
    do; the lower 4 bytes of a 64-bit address inside code do not (kept only when the
    instruction there is read and points at `va`)."""
    data, image = run.data, run.image
    sure = set(_stored(data, va.to_bytes(image.bits // 8, "little")))
    if image.arch == "x64":
        for tail in tails:
            sure |= set(_relative(data, image, va, tail))
    weak = set()
    if image.bits == 64 and va < 1 << 32 and run.md is not None:
        weak = {at for at in _stored(data, va.to_bytes(4, "little")) if _is_code(image, at)}
    return {at: at in sure for at in sorted(sure | weak)}


def _stored(data, needle: bytes) -> list[int]:
    found, at = [], stepped(data, needle)
    while at >= 0 and len(found) < REFS * 4:
        found.append(at)
        at = stepped(data, needle, at + 1)
    return found


def _relative(data, image: Image, va: int, tail: int):
    """Offsets `p` in code where the 4 bytes are a displacement that lands on `va` from the end
    of an instruction ending `tail` bytes later: va == address(p) + 4 + tail + disp. Over 64 KB
    of positions the displacement's upper two bytes take at most two values, so each step is two
    plain searches for those bytes and an exact check of what they find."""
    for sec in (s for s in image.sections if s.code):
        for low in range(sec.raw, sec.raw + sec.size - 3, WINDOW):
            high = min(low + WINDOW, sec.raw + sec.size - 3)  # positions low..high-1
            first = va - (sec.va + low - sec.raw + 4 + tail)  # the displacement at `low`
            for upper in {(first >> 16) & 0xFFFF, ((first - (high - low - 1)) >> 16) & 0xFFFF}:
                needle = upper.to_bytes(2, "little")
                at = data.find(needle, low + 2, high + 3)
                while at >= 0:
                    disp = int.from_bytes(data[at - 2 : at + 2], "little", signed=True)
                    if sec.va + at - 2 - sec.raw + 4 + tail + disp == va:
                        yield at - 2
                    at = data.find(needle, at + 1, high + 3)


def _reference(run: _Run, at: int, via: int | None, goal: int, sure: bool) -> dict | None:
    image, sec = run.image, run.image.section(at)
    kind = "code" if sec is not None and sec.code else "pointer"
    row = {"offset": at, "va": image.va(at), "section": sec.name if sec else None, "kind": kind}
    row |= {} if via is None else {"via": via}
    if kind == "pointer" or run.md is None:
        return row
    found = code.around(run.md, run.data, image, at, goal)
    if found is None:
        return row | {"unread": UNREAD} if sure else None
    ins = found[0][found[1]]
    bounds = image.function(ins.address)
    row |= {"offset": image.offset(ins.address), "va": ins.address, "instruction": code.text(ins)}
    row["function"] = None if bounds is None else list(bounds)
    near = code.constants(run.data, image, found, run.ask, run.name)
    cut = len(near) - NEAREST if run.ask.value is None else 0
    row["constants"] = near[:NEAREST] if cut > 0 else near
    return row | ({"moreConstants": cut} if cut > 0 else {})


def _sign(run: _Run, targets: list[dict]) -> None:
    """A signature for the first constants only: each one reads the file again."""
    rows = [c for t in targets for r in t["references"] for c in r.get("constants", ())]
    for row in rows[:SIGNED]:
        code.sign(run.data, run.image, row)
    if len(rows) > SIGNED:
        said = f"signatures for the first {SIGNED} of {len(rows)} constants"
        run.say(f"{said}: give --value to keep only the ones that matter", "warn")


def _report(run: _Run, file: Path, what: dict, targets: list[dict], seconds: float) -> dict:
    used = [t for t in targets if t["references"]]
    lone = [t for t in targets if not t["references"] and t.get("whole")]
    refs = sum(len(t["references"]) for t in used)
    constants = sum(len(r.get("constants", ())) for t in used for r in t["references"])
    if lone and not used:
        run.say(NO_REFERENCE, "warn")
    run.say(f"{refs} reference(s), {constants} constant(s) beside them in {clock(seconds)}")
    report = {"file": str(file), "image": f"{run.image.kind} {run.image.arch}"}
    report |= {"asked": {**what, **asdict(run.ask)}, "targets": used, "unreferenced": lone}
    return report | {"references": refs, "constants": constants, "seconds": round(seconds, 2)}


def _saved(run: _Run, report: dict, save_to) -> dict:
    if save_to is not None:
        folder = Path(save_to) / FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        path = ws.next_free(folder / f"{time.strftime('%Y%m%d-%H%M%S')}-refs.json")
        report["saved"] = str(path)
        run.say(f"Results saved: {path}")
    report["warnings"] = run.warnings
    if save_to is not None:
        write_atomic(Path(report["saved"]), json.dumps(report, indent=1))
    return report
