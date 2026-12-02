"""The Doom conversion and the collection after the profiling pass: the whole-buffer picture
conversion gives exactly what a pixel at a time gives (property test against that slow way), the
packer lists a WAD without encoding a picture, a WAD's lumps are converted on the run's pool in
order, and collection asks the file system once for what it can know."""

from __future__ import annotations

import os
import random
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_doom import PALETTE, make_picture, make_wad, png_pixels
from viwo.contracts import CancelToken
from viwo.core.pipeline import collect
from viwo.plugins.doom import lumps, pack, wad


def slow_picture(data: bytes, palette: bytes) -> tuple[int, int, bytes] | None:
    """The picture format a pixel at a time, as it was written first: (width, height, RGBA)."""
    width, height = struct.unpack_from("<HH", data)
    offsets = struct.unpack_from(f"<{width}I", data, 8)
    pixels: list[int | None] = [None] * (width * height)
    try:
        for x, start in enumerate(offsets):
            top, pos = -1, start
            for _ in range(2 * height + 64):
                if data[pos] == 0xFF:
                    break
                delta, length = data[pos], data[pos + 1]
                top = top + delta if delta <= top else delta
                body = data[pos + 3 : pos + 3 + length]
                if len(body) != length:
                    raise IndexError
                for i, value in enumerate(body):
                    if 0 <= top + i < height:
                        pixels[(top + i) * width + x] = value
                pos += length + 4
            else:
                raise IndexError
    except IndexError:
        return None
    table = [palette[i * 3 : i * 3 + 3] + b"\xff" for i in range(256)]
    rgba = b"".join(b"\0\0\0\0" if i is None else table[i] for i in pixels)
    return width, height, rgba


def random_picture(rng: random.Random) -> bytes:
    """A picture with a few posts per column: overlapping, running past the bottom, or cut."""
    width, height = rng.randint(1, 9), rng.randint(1, 12)
    columns = []
    for _ in range(width):
        column = bytearray()
        for _ in range(rng.randint(0, 4)):
            top, length = rng.randint(0, height + 2), rng.randint(0, 6)
            column += bytes([top, length, 0]) + bytes(rng.randrange(256) for _ in range(length))
            column += b"\0"
        columns.append(bytes(column) + (b"\xff" if rng.random() > 0.05 else b""))
    table, body, at = b"", b"", 8 + 4 * width
    for column in columns:
        table, body = table + struct.pack("<I", at + len(body)), body + column
    return (
        struct.pack("<HHhh", width, height, rng.randint(-9, 9), rng.randint(-9, 9)) + table + body
    )


class PictureTests(unittest.TestCase):
    def test_whole_buffer_conversion_is_the_pixel_by_pixel_one(self) -> None:
        rng, shown, refused = random.Random(4), 0, 0
        for _ in range(600):
            data = random_picture(rng)
            want, got = slow_picture(data, PALETTE), lumps.picture(data, PALETTE)
            if want is None:
                self.assertIsNone(got)
                self.assertIsNone(lumps.picture(data, PALETTE, encode=False))
                refused += 1
                continue
            self.assertEqual(png_pixels(got)[:3], want)
            self.assertEqual(lumps.picture(data, PALETTE, encode=False), b"")  # named, not made
            shown += 1
        self.assertGreater(min(shown, refused), 10)  # both kinds were met

    def test_a_clear_pixel_is_four_zero_bytes_and_a_short_palette_reads_black(self) -> None:
        self.assertEqual(
            lumps._rgba(b"\x01\x02", PALETTE, b"\xff\x00"), b"\x03\x04\x05\xff" + bytes(4)
        )
        self.assertEqual(lumps._rgba(b"\x01", PALETTE), b"\x03\x04\x05\xff")
        self.assertEqual(lumps._rgba(b"\x00\x05", PALETTE[:6]), b"\x00\x01\x02\xff\x00\x00\x00\xff")
        flat = bytes(range(256)) * 16
        self.assertEqual(
            png_pixels(lumps.flat(flat, PALETTE))[2][:8],
            PALETTE[:3] + b"\xff" + PALETTE[3:6] + b"\xff",
        )
        self.assertEqual(lumps.flat(flat, PALETTE, encode=False), b"")
        self.assertIsNone(lumps.flat(b"\0" * 100, PALETTE, encode=False))


class WadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        entries = [("PLAYPAL", PALETTE), ("TITLEPIC", make_picture()), ("NOTE", b"hello\n")]
        entries += [("note", b"other\n"), ("F_START", b""), ("FLOOR", bytes(4096))]
        entries += [("F_END", b"")]
        self.wad = make_wad(self.root / "game.wad", entries, b"IWAD")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def ctx(self, each=None) -> SimpleNamespace:
        plain = lambda fn, items, cancel=None: map(fn, items)  # noqa: E731
        return SimpleNamespace(game_root=self.root, options={}, cancel=CancelToken(),
                               each=each or plain, log=lambda *a, **k: None)  # fmt: skip

    def test_lumps_are_converted_on_the_pool_and_written_in_order(self) -> None:
        seen = []

        def each(fn, items, cancel=None):  # the run's pool: every item goes through it
            for item in items:
                seen.append(item[0][0].name)
                yield fn(item)

        out = wad.WadBuiltin().extract(self.wad, self.root / "out", self.ctx(each))
        self.assertTrue(out.ok, out.error)
        self.assertEqual(seen, ["PLAYPAL", "TITLEPIC", "NOTE", "NOTE", "FLOOR"])
        names = sorted(
            p.relative_to(self.root / "out").as_posix()
            for p in (self.root / "out").rglob("*")
            if p.is_file()
        )
        self.assertEqual(names, ["flats/FLOOR.png", "graphics/TITLEPIC.png", "lumps/PLAYPAL.lmp",
                                 "text/NOTE.txt", "text/NOTE__1.txt"])  # fmt: skip
        self.assertEqual((self.root / "out" / "text" / "NOTE__1.txt").read_bytes(), b"other\n")

    def test_a_folder_is_made_once_and_a_name_looked_up_only_when_used(self) -> None:
        write, target = wad._writer(), self.root / "w" / "sub" / "a.txt"
        with mock.patch.object(Path, "exists", side_effect=AssertionError("asked the disk")):
            write(target, b"1")
            with mock.patch.object(Path, "mkdir", side_effect=AssertionError("made again")):
                write(target.with_name("b.txt"), b"2")
        write(target.with_name("A.TXT"), b"3")  # the same name to Windows: the next free one
        kept = sorted(p.name for p in target.parent.iterdir())
        self.assertEqual(len(kept), 3)
        self.assertEqual(target.read_bytes(), b"1")

    def test_the_packer_lists_a_wad_without_making_a_picture(self) -> None:
        with mock.patch.object(lumps, "png", side_effect=AssertionError("a PNG was encoded")):
            listed = pack.members(self.wad, PALETTE)
        self.assertEqual(listed["graphics/TITLEPIC.png"], (1, "picture"))
        self.assertEqual(listed["flats/FLOOR.png"], (5, "flat"))
        self.assertEqual(
            (listed["text/NOTE.txt"], listed["text/NOTE__1.txt"]), ((2, "raw"), (3, "raw"))
        )


class CollectTests(unittest.TestCase):
    def test_copies_of_one_file_cost_one_hash_and_a_folder_one_mkdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staging, ws = root / "staging", root / "ws"
            for sub in ("a", "b", "c", "d"):
                (staging / sub).mkdir(parents=True)
                (staging / sub / "same.bin").write_bytes(b"one content")
            (staging / "d" / "same.bin").write_bytes(b"another content!")
            source = collect.Source(staging, True, "game")
            hashed, real, made = [], collect.sha256, Path.mkdir

            def counted(path):
                hashed.append(Path(path).parent.name)
                return real(path)

            def mkdir(self, *args, **kwargs):
                if kwargs.get("parents"):  # the collector's own call, not pathlib's second try
                    made_dirs.append(self.name)
                return made(self, *args, **kwargs)

            made_dirs: list[str] = []
            with (
                mock.patch.object(collect, "sha256", counted),
                mock.patch.object(Path, "mkdir", mkdir),
            ):
                report = collect.collect([source], ws, None, set(), CancelToken())
            self.assertEqual(sorted(hashed), ["a", "b", "c", "d"])  # the placed copy: not again
            self.assertEqual(made_dirs.count("bin"), 1)
            self.assertEqual(
                sorted(p.name for p in (ws / "bin").iterdir()), ["same.bin", "same__1.bin"]
            )
            self.assertEqual([(p["path"], p["size"]) for p in report.provenance], [
                ("bin/same.bin", 11), ("bin/same.bin", 11), ("bin/same.bin", 11),
                ("bin/same__1.bin", 16)])  # fmt: skip
            self.assertEqual(report.collected, 2)

    def test_a_file_already_in_the_workspace_is_compared_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ws" / "bin").mkdir(parents=True)
            (root / "ws" / "bin" / "old.bin").write_bytes(b"kept")
            for sub, body in (("a", b"kept"), ("b", b"kept"), ("c", b"new!")):
                (root / "st" / sub).mkdir(parents=True)
                (root / "st" / sub / "old.bin").write_bytes(body)
            report = collect.collect([collect.Source(root / "st", True, "g")], root / "ws", None,
                                     set(), CancelToken())  # fmt: skip
            self.assertEqual(
                [p["path"] for p in report.provenance],
                ["bin/old.bin", "bin/old.bin", "bin/old__1.bin"],
            )
            self.assertEqual((root / "ws" / "bin" / "old__1.bin").read_bytes(), b"new!")

    def test_off_windows_the_file_system_is_asked_and_a_refused_rename_is_moved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, known = Path(tmp), collect._Known()
            (root / "there.bin").write_bytes(b"x")
            with mock.patch.object(collect.os, "name", "posix"):
                self.assertTrue(collect._there(root / "there.bin", known))
                self.assertFalse(collect._there(root / "absent.bin", known))
            self.assertEqual(known.names, {})
            with mock.patch.object(collect.os, "name", "nt"):
                self.assertTrue(collect._there(root / "THERE.BIN", known) or os.name != "nt")
                self.assertFalse(collect._there(root / "gone" / "x.bin", known))  # no such folder
            with mock.patch.object(collect.os, "rename", side_effect=OSError("another volume")):
                collect._moved(root / "there.bin", root / "moved.bin")
            self.assertEqual((root / "moved.bin").read_bytes(), b"x")
            self.assertFalse((root / "there.bin").exists())


if __name__ == "__main__":
    unittest.main()
