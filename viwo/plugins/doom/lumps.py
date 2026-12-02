"""Doom lump decoders: pictures, flats and DMX sounds to PNG / WAV; formats by magic bytes."""

import io
import math
import struct
import wave
import zlib

MAGIC = (
    (b"\x89PNG", ".png"),
    (b"MUS\x1a", ".mus"),
    (b"MThd", ".mid"),
    (b"OggS", ".ogg"),
    (b"fLaC", ".flac"),
    (b"ID3", ".mp3"),
    (b"IMPM", ".it"),
    (b"Extended Module", ".xm"),
)
TEXT_BYTES = frozenset(range(32, 127)) | {9, 10, 13}


def by_magic(data: bytes) -> str:
    """File suffix for self-describing lumps, "" when unknown."""
    for magic, suffix in MAGIC:
        if data.startswith(magic):
            return suffix
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    return ".s3m" if data[44:48] == b"SCRM" else ""


def is_text(data: bytes) -> bool:
    return bool(data) and all(b in TEXT_BYTES for b in data[:4096])


def png(width: int, height: int, rgba: bytes, offsets: tuple[int, int] | None = None) -> bytes:
    """RGBA PNG; offsets go into a grAb chunk (the ZDoom convention) for the round trip."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    grab = chunk(b"grAb", struct.pack(">ii", *offsets)) if offsets is not None else b""
    body = chunk(b"IDAT", zlib.compress(raw, 6))
    return b"\x89PNG\r\n\x1a\n" + head + grab + body + chunk(b"IEND", b"")


FULL = b"\xff" * 4096  # a drawn run as long as the tallest picture


def _rgba(indices: bytes, palette: bytes, drawn: bytes | None = None) -> bytes:
    """RGBA of palette indices, a channel at a time: translate, mask, interleave, each one call
    over the whole picture (a pixel at a time in Python was most of a Doom extraction).
    `drawn` holds 0xFF for a pixel that was drawn and 0 for a clear one, which comes out as
    00 00 00 00; None: every pixel is drawn. A palette cut short reads black."""
    count = len(indices)
    out = bytearray(4 * count)
    mask = None if drawn is None else int.from_bytes(drawn, "big")
    for channel in range(3):
        plane = indices.translate(palette[channel:768:3].ljust(256, b"\0"))
        if mask is not None:
            plane = (int.from_bytes(plane, "big") & mask).to_bytes(count, "big")
        out[channel::4] = plane
    out[3::4] = b"\xff" * count if drawn is None else drawn
    return bytes(out)


def _column(data: bytes, start: int, height: int, pixels: bytearray, drawn: bytearray, at: int):
    """One column's posts into `pixels` and `drawn` from `at` (the column's first row); more
    posts than the height could hold is damage (a crafted lump could replay one long run of
    empty posts for every column)."""
    top, pos = -1, start
    for _ in range(2 * height + 64):
        if data[pos] == 0xFF:
            return
        delta, length = data[pos], data[pos + 1]
        top = top + delta if delta <= top else delta  # tall patches (DeePsea)
        body = data[pos + 3 : pos + 3 + length]
        if len(body) != length:
            raise IndexError("post runs past the lump")
        low, high = max(top, 0), min(top + length, height)  # the rows inside the picture
        if low < high:
            pixels[at + low : at + high] = body[low - top : high - top]
            drawn[at + low : at + high] = FULL[: high - low]
        pos += length + 4
    raise IndexError("a column runs on past its height")


def picture(data: bytes, palette: bytes, encode: bool = True) -> bytes | None:
    """Doom picture format (patches, sprites, menu graphics) to PNG, None if not one. With
    `encode` off the lump is only checked: b"" for a picture (no PNG is made)."""
    if len(data) < 12:
        return None
    width, height, left, top = struct.unpack_from("<HHhh", data)
    table = 8 + 4 * width
    if not (0 < width <= 4096 and 0 < height <= 4096) or len(data) < table:
        return None
    offsets = struct.unpack_from(f"<{width}I", data, 8)
    if any(not table <= o < len(data) for o in offsets):
        return None
    pixels, drawn = bytearray(width * height), bytearray(width * height)  # column by column
    try:
        for x, start in enumerate(offsets):
            _column(data, start, height, pixels, drawn, x * height)
    except IndexError:
        return None
    if not encode:
        return b""
    rows = lambda columns: b"".join(columns[y::height] for y in range(height))  # noqa: E731
    return png(width, height, _rgba(rows(pixels), palette, rows(drawn)), (left, top))


def flat(data: bytes, palette: bytes, encode: bool = True) -> bytes | None:
    """Raw palettized flats: power-of-two squares, or 64x128 (Heretic/Hexen scrolling flats).
    With `encode` off: b"" for a flat (no PNG is made)."""
    side = math.isqrt(len(data))
    if len(data) == 8192:
        width, height = 64, 128
    elif side * side == len(data) and side in (16, 32, 64, 128, 256, 512, 1024):
        width = height = side
    else:
        return None
    return png(width, height, _rgba(data, palette)) if encode else b""


def dmx_sound(data: bytes) -> bytes | None:
    """DMX digital sound (format 3, unsigned 8-bit mono) to WAV; 16 pad bytes each side."""
    if len(data) < 8:
        return None
    kind, rate, count = struct.unpack_from("<HHI", data)
    if kind != 3 or not 4000 <= rate <= 96000 or count > len(data) - 8:
        return None
    samples = data[8 : 8 + count]
    samples = samples[16:-16] if len(samples) > 32 else samples
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 1, rate, 0, "NONE", "not compressed"))  # mono, 8-bit, the lump's rate
        wav.writeframes(samples)
    return out.getvalue()
