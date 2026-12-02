"""The stepped searches (core/carve/seek.py) answer exactly what `bytes.find` answers, on bytes
and on a mapped file, whatever the window: property tests with a window of a few bytes, so every
needle crosses a window edge many times. And the tool lookup's folder listings (os/_lookup.py)
see a file the moment it is written."""

from __future__ import annotations

import mmap
import os
import random
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from viwo.core.carve import seek
from viwo.os import _lookup


def every(data: bytes, needle: bytes, end: int) -> list[int]:
    out, pos = [], data.find(needle, 0, end)
    while pos >= 0:
        out.append(pos)
        pos = data.find(needle, pos + 1, end)
    return out


class SeekTests(unittest.TestCase):
    def test_find_is_bytes_find_whatever_the_window(self) -> None:
        rng = random.Random(3)
        for step in (1, 2, 5, 16):
            with mock.patch.object(seek, "STEP", step):
                for _ in range(200):
                    data = bytes(rng.choice(b"ab\0") for _ in range(rng.randint(0, 80)))
                    needle = bytes(rng.choice(b"ab\0") for _ in range(rng.randint(1, 4)))
                    pos, end = rng.randint(0, len(data) + 2), rng.randint(0, len(data) + 2)
                    self.assertEqual(seek.find(data, needle, pos, end), data.find(needle, pos, end))
                    self.assertEqual(seek.find(data, needle, pos), data.find(needle, pos))

    def test_find_all_is_every_overlapping_place_in_order_up_to_the_limit(self) -> None:
        rng = random.Random(5)
        for step in (1, 3, 8):
            with mock.patch.object(seek, "STEP", step):
                for _ in range(120):
                    data = bytes(rng.choice(b"ab") for _ in range(rng.randint(0, 90)))
                    needles = [b"a", b"ab", b"aba", b"bb", b"abab"][: rng.randint(1, 5)]
                    end, limit = rng.randint(0, len(data)), rng.randint(1, 12)
                    found = seek.find_all(data, needles, end, limit)
                    for needle in needles:
                        self.assertEqual(found[needle], every(data, needle, end)[:limit])
        self.assertEqual(seek.find_all(b"abc", [], 3, 5), {})

    def test_a_mapped_file_and_a_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.bin"
            body = bytearray(3 * 4096)
            body[4094:4098], body[-4:] = b"RIFF", b"OggS"
            path.write_bytes(bytes(body))
            with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as m:
                with mock.patch.object(seek, "STEP", 4096):  # RIFF lies across two windows
                    found = seek.find_all(m, [b"RIFF", b"OggS", b"none"], len(m), 9)
                    self.assertEqual(found, {b"RIFF": [4094], b"OggS": [len(m) - 4], b"none": []})
                    self.assertEqual(seek.find(m, b"OggS", 5000), len(m) - 4)
                    stopped = SimpleNamespace(cancelled=True)
                    self.assertEqual(seek.find_all(m, [b"RIFF"], len(m), 9, stopped), {b"RIFF": []})


class LookupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _lookup._listings.clear()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_file_written_a_moment_later_is_seen(self) -> None:
        folder = str(self.root)
        self.assertEqual(_lookup.names_in(folder), frozenset())
        (self.root / "Tool.exe").write_bytes(b"")  # within the same clock tick, as likely as not
        self.assertEqual(_lookup.names_in(folder), {os.path.normcase("Tool.exe")})
        self.assertNotIn(folder, _lookup._listings)  # a folder that just changed is not kept
        (self.root / "Tool.exe").unlink()
        self.assertEqual(_lookup.names_in(folder), frozenset())
        gone = str(self.root / "no-such-folder")
        self.assertEqual(_lookup.names_in(gone), frozenset())

    def test_a_quiet_folder_is_listed_once_until_it_changes(self) -> None:
        folder = str(self.root)
        (self.root / "a.exe").write_bytes(b"")
        long_ago = time.time() - 3600
        os.utime(folder, (long_ago, long_ago))
        first = _lookup.names_in(folder)
        with mock.patch.object(_lookup.os, "stat", side_effect=AssertionError("looked at")):
            self.assertIs(_lookup.names_in(folder), first)  # a burst of lookups: not even a look
        with (
            mock.patch.object(_lookup, "BURST", 0),
            mock.patch.object(_lookup.os, "scandir", side_effect=AssertionError("listed again")),
        ):
            self.assertIs(_lookup.names_in(folder), first)  # one look, its time stands
        (self.root / "b.exe").write_bytes(b"")  # the folder's time moves: listed again
        with mock.patch.object(_lookup, "BURST", 0):
            self.assertEqual(len(_lookup.names_in(folder)), 2)
        with (
            mock.patch.object(_lookup, "BURST", 0),
            mock.patch.object(_lookup.os, "scandir", side_effect=OSError("refused")),
        ):
            os.utime(folder, (long_ago - 5, long_ago - 5))
            self.assertEqual(_lookup.names_in(folder), frozenset())  # unreadable: no names

    def test_which_is_shutil_which(self) -> None:
        name = "viwotool.cmd" if os.name == "nt" else "viwotool"
        tool = self.root / "bin" / name
        tool.parent.mkdir()
        tool.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n")
        tool.chmod(0o755)
        path = os.pathsep.join([str(self.root / "empty"), str(tool.parent)])
        with mock.patch.dict(os.environ, {"PATH": path}):
            for asked in ("viwotool", name, "viwo-no-such-tool"):
                self.assertEqual(_lookup.which(asked), shutil.which(asked), asked)
            self.assertEqual(_lookup.which(str(tool)), shutil.which(str(tool)))  # a path as is
            self.assertIsNotNone(_lookup.which("viwotool"))


if __name__ == "__main__":
    unittest.main()
