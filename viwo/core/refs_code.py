"""The code side of `viwo refs` (doc 6.10): the instruction a reference sits in, the instructions
around it, and every constant those instructions carry, each as a patch set entry. Disassembly is
capstone's (BSD, a pinned Python package, optional): without it references are still found, but
not read as code. x86 and x64 only."""

from dataclasses import dataclass

from viwo.contracts.errors import ViwoError

from .patch_tools import signature
from .refs_image import Image

BACK, AHEAD, STARTS = 192, 512, 16  # bytes read around a reference when no function is known
SKIPPED = ("jump", "call", "ret")


@dataclass(frozen=True)
class Ask:
    value: int | None = None  # only constants equal to this
    to: int | None = None  # what the constant should become
    window: int = 40  # instructions looked at before and after the reference

    def __post_init__(self) -> None:
        if not 1 <= self.window <= 2000:
            raise ViwoError("invalid_request", "the window is 1 to 2000 instructions each side")


def engine(image: Image):
    """A capstone disassembler for the image, None when capstone is missing or the code is not
    x86/x64."""
    if image.arch not in ("x64", "x86"):
        return None
    try:
        import capstone
    except ImportError:
        return None
    mode = capstone.CS_MODE_64 if image.arch == "x64" else capstone.CS_MODE_32
    md = capstone.Cs(capstone.CS_ARCH_X86, mode)
    md.detail = True
    return md


def around(md, data, image: Image, at: int, target: int) -> tuple[list, int] | None:
    """(instructions, index): the instructions around file offset `at`, and which of them holds
    the bytes there and really points at `target`. Read from the function's start when the file
    lists its functions; else from a few starts before, until one reading lands on it."""
    sec, va = image.section(at), image.va(at)
    last, first = sec.raw + sec.size, max(sec.raw, at - BACK)
    tries = [(start, at + AHEAD) for start in range(first, min(first + STARTS, at + 1))]
    bounds = image.function(va)
    if bounds is not None and image.offset(bounds[0]) is not None:
        tries.insert(0, (image.offset(bounds[0]), image.offset(bounds[0]) + bounds[1] - bounds[0]))
    mask = (1 << image.bits) - 1
    for start, end in tries:
        rows = list(md.disasm(data[start : min(end, last)], image.va(start)))
        held = (i for i, ins in enumerate(rows) if ins.address <= va < ins.address + ins.size)
        index = next(held, -1)
        if index >= 0 and _points_at(rows[index], target, mask):
            return rows, index
    return None


def _points_at(ins, target: int, mask: int) -> bool:
    from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_EIP, X86_REG_RIP

    for op in ins.operands:
        if op.type == X86_OP_IMM and (op.imm - target) & mask == 0:
            return True
        if op.type != X86_OP_MEM or op.mem.index:
            continue
        relative = op.mem.base in (X86_REG_RIP, X86_REG_EIP)
        origin = ins.address + ins.size if relative else 0
        if (relative or not op.mem.base) and (origin + op.mem.disp - target) & mask == 0:
            return True
    return False


def text(ins) -> str:
    return f"{ins.mnemonic} {ins.op_str}".strip()


def constants(data, image: Image, found: tuple[list, int], ask: Ask, name: str) -> list[dict]:
    """Every constant in the instructions around the reference (jump and call targets left out),
    nearest first: where its bytes are, what they hold, and the patch entry that changes them."""
    rows, index = found
    out = []
    for i in range(max(0, index - ask.window), min(len(rows), index + ask.window + 1)):
        ins = rows[i]
        if not ins.imm_size or any(ins.group(g) for g in _groups()):
            continue
        at = image.offset(ins.address) + ins.imm_offset
        raw = bytes(data[at : at + ins.imm_size])
        if ask.value is not None and not _holds(raw, ask.value):
            continue
        row = {"offset": at, "va": ins.address, "size": ins.imm_size, "instruction": text(ins)}
        row |= {"value": int.from_bytes(raw, "little", signed=True), "distance": i - index}
        row["patch"] = {"file": name, "offset": hex(at), "original": raw.hex(" ")}
        row |= _wanted(ins, row, ask.to)
        out.append(row)
    return sorted(out, key=lambda r: (abs(r["distance"]), r["distance"]))


def _groups() -> tuple:
    import capstone

    return capstone.CS_GRP_JUMP, capstone.CS_GRP_CALL, capstone.CS_GRP_RET


def _holds(raw: bytes, value: int) -> bool:
    bits = len(raw) * 8
    return -(1 << bits - 1) <= value < 1 << bits and value % (1 << bits) == int.from_bytes(
        raw, "little"
    )


def _wanted(ins, row: dict, to: int | None) -> dict:
    """The entry's `patched` bytes for the wanted value, or why it cannot be written there: a
    one-byte constant the CPU widens with its sign holds -128..127, not 128."""
    if to is None:
        return {}
    bits = row["size"] * 8
    widened = max((op.size for op in ins.operands), default=0) > row["size"]
    low, high = -(1 << bits - 1), (1 << bits - 1) if widened else (1 << bits)
    if not low <= to < high:
        why = (
            f"{to} does not fit: this instruction holds {low}..{high - 1} in {row['size']} byte(s)"
        )
        return {"fits": False, "why": why + "; it needs a longer instruction (an `asm` patch)"}
    row["patch"]["patched"] = (to % (1 << bits)).to_bytes(row["size"], "little").hex(" ")
    return {"fits": True}


def sign(data, image: Image, row: dict) -> None:
    """Adds the AOB form (doc 18.8): a unique pattern from the instruction's first byte."""
    start = image.offset(row["va"])
    try:
        pattern, at = signature(data, start)
    except ViwoError as exc:
        row["signature"] = {"error": exc.message}
        return
    row["signature"] = {"pattern": pattern, "at": at + row["offset"] - start}
