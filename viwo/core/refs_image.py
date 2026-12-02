"""How an executable file is laid out in memory (doc 6.10): which file bytes load at which
address, which of them are code, and where its functions begin and end when the file says so.
PE (Windows) and ELF (Linux, Android) images are read; anything else has no addresses."""

import struct
from bisect import bisect_right
from dataclasses import dataclass

PE_MACHINES = {0x8664: ("x64", 64), 0x14C: ("x86", 32), 0xAA64: ("arm64", 64), 0x1C4: ("arm", 32)}
ELF_MACHINES = {62: "x64", 3: "x86", 183: "arm64", 40: "arm"}
PE_CODE, ELF_CODE, PT_LOAD = 0x20000000, 1, 1


@dataclass(frozen=True)
class Section:
    name: str
    va: int  # where its first byte loads
    raw: int  # where that byte is in the file
    size: int  # bytes present in the file
    code: bool


@dataclass(frozen=True)
class Image:
    kind: str  # PE | ELF
    arch: str  # x64 | x86 | arm64 | arm | machine <n>
    bits: int
    sections: tuple
    starts: tuple = ()  # function start addresses, sorted (x64 PE: its exception table)
    ends: tuple = ()

    def section(self, offset: int) -> Section | None:
        return next((s for s in self.sections if s.raw <= offset < s.raw + s.size), None)

    def va(self, offset: int) -> int | None:
        sec = self.section(offset)
        return None if sec is None else sec.va + offset - sec.raw

    def offset(self, va: int) -> int | None:
        hit = next((s for s in self.sections if s.va <= va < s.va + s.size), None)
        return None if hit is None else hit.raw + va - hit.va

    def function(self, va: int) -> tuple[int, int] | None:
        """(start, end) of the function that holds `va`, when the file lists its functions."""
        i = bisect_right(self.starts, va) - 1
        return (self.starts[i], self.ends[i]) if i >= 0 and va < self.ends[i] else None


def layout(data) -> Image | None:
    """The image a file holds, None for a file that is no PE or ELF (or a cut one)."""
    try:
        if data[:2] == b"MZ":
            return _pe(data)
        if data[:4] == b"\x7fELF" and data[5] == 1:  # little-endian only
            return _elf(data)
    except (struct.error, IndexError, ValueError):
        return None
    return None


def _pe(data) -> Image | None:
    head = struct.unpack_from("<I", data, 0x3C)[0]
    if data[head : head + 4] != b"PE\0\0":
        return None
    machine, count = struct.unpack_from("<HH", data, head + 4)
    opt = head + 24
    wide = struct.unpack_from("<H", data, opt)[0] == 0x20B
    base = struct.unpack_from("<Q" if wide else "<I", data, opt + (24 if wide else 28))[0]
    table = opt + struct.unpack_from("<H", data, head + 20)[0]
    sections = []
    for at in range(table, table + count * 40, 40):
        _vsize, va, raw_size, raw = struct.unpack_from("<IIII", data, at + 8)
        flags = struct.unpack_from("<I", data, at + 36)[0]
        name = bytes(data[at : at + 8]).rstrip(b"\0").decode("latin-1")
        sections.append(Section(name, base + va, raw, raw_size, bool(flags & PE_CODE)))
    arch, bits = PE_MACHINES.get(machine, (f"machine {machine:#x}", 64 if wide else 32))
    image = Image("PE", arch, bits, tuple(sections))
    if arch != "x64":
        return image
    rva, size = struct.unpack_from("<II", data, opt + 112 + 8 * 3)  # the exception directory
    starts, ends = _functions(data, image, base, base + rva, size)
    return Image("PE", arch, bits, tuple(sections), starts, ends)


def _functions(data, image: Image, base: int, va: int, size: int) -> tuple[tuple, tuple]:
    """Function bounds of an x64 PE: each 12-byte entry of .pdata is (begin, end, unwind)."""
    at = image.offset(va) if size else None
    if at is None:
        return (), ()
    rows = sorted(
        (begin, end)
        for begin, end, _unwind in struct.iter_unpack("<III", data[at : at + size - size % 12])
        if begin < end
    )
    return tuple(base + b for b, _ in rows), tuple(base + e for _, e in rows)


def _elf(data) -> Image | None:
    wide = data[4] == 2
    machine = struct.unpack_from("<H", data, 18)[0]
    table = struct.unpack_from("<Q" if wide else "<I", data, 32 if wide else 28)[0]
    entry, count = struct.unpack_from("<HH", data, 54 if wide else 42)
    sections = []
    for at in range(table, table + count * entry, entry):
        if wide:
            kind, flags, raw, va, _pa, size = struct.unpack_from("<IIQQQQ", data, at)
        else:
            kind, raw, va, _pa, size, _mem, flags = struct.unpack_from("<IIIIIII", data, at)
        if kind == PT_LOAD and size:
            sections.append(Section("LOAD", va, raw, size, bool(flags & ELF_CODE)))
    arch = ELF_MACHINES.get(machine, f"machine {machine}")
    return Image("ELF", arch, 64 if wide else 32, tuple(sections))
