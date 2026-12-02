"""What the profiling pass changed stays right: a file's head and tail come from one open and
serve every identifier, hashing and searching read fitting pieces whatever the file's size (and
whatever size it was last seen with), the pins are parsed once per version of their file, and
files are counted from folder listings."""

from __future__ import annotations

import hashlib
import json
import os
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from viwo.contracts import workspace as ws
from viwo.contracts.slots import Match, SlotDefinition
from viwo.core import search, thirdparty
from viwo.core.pipeline import collect, identify, probe
from viwo.core.search_query import build


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class EndsTests(Case):
    def test_head_and_tail_of_any_size_from_one_open(self) -> None:
        for size in (0, 5, 64, 65, 200):
            body = bytes(range(256))[:size] if size <= 256 else b""
            path = self.root / f"f{size}.bin"
            path.write_bytes(body)
            with mock.patch("builtins.open", wraps=open) as opened:
                head, tail = probe.ends(path, 64)
            self.assertEqual((head, tail), (body[:64], body[-64:] if body else b""))
            self.assertEqual(opened.call_count, 1)
        self.assertEqual(probe.ends(self.root / "none.bin", 64), (b"", b""))
        with mock.patch("builtins.open", side_effect=OSError("locked")):
            (self.root / "locked.bin").write_bytes(b"x")
            self.assertEqual(probe.ends(self.root / "locked.bin", 64), (b"", b""))

    def test_every_identifier_gets_the_same_read(self) -> None:
        path, seen = self.root / "blob.dat", []
        path.write_bytes(b"HEAD" + bytes(300) + b"TAIL")

        def look(_path, head, tail):
            seen.append((head[:4], tail[-4:]))
            return None

        def found(file, head, tail):
            seen.append((head[:4], tail[-4:]))
            return Match("unarchive.b", file)

        slots = [
            SlotDefinition("unarchive.a", "unarchive", "t", "x", identify=look),
            SlotDefinition("unarchive.b", "unarchive", "t", "x", identify=found, fallback=True),
        ]
        with mock.patch.object(identify, "ends", wraps=probe.ends) as read:
            match = identify.identify(path, slots)
        self.assertEqual(match.slot_id, "unarchive.b")
        self.assertEqual(seen, [(b"HEAD", b"TAIL")] * 2)
        self.assertEqual(read.call_count, 1)


class ReadTests(Case):
    def test_a_hash_is_the_files_whatever_the_piece_read(self) -> None:
        path = self.root / "data.bin"
        body = os.urandom(1000)
        path.write_bytes(body)
        for piece in (1, 7, 999, 1000, 1001, collect.READ):
            with mock.patch.object(collect, "READ", piece):
                self.assertEqual(collect.sha256(path), hashlib.sha256(body).hexdigest())
        (self.root / "empty.bin").write_bytes(b"")
        self.assertEqual(collect.sha256(self.root / "empty.bin"), hashlib.sha256().hexdigest())

    def test_a_search_finds_the_same_whatever_size_the_file_was_seen_with(self) -> None:
        rng = random.Random(9)
        path = self.root / "blob.bin"
        for _ in range(25):
            body = bytes(rng.choice(b"ab") for _ in range(rng.randint(0, 400)))
            path.write_bytes(body)
            truth = [i for i in range(len(body)) if body.startswith(b"aba", i)]
            for chunk, small in ((8, 1), (16, 4), (64, 64), (1 << 20, 1 << 16)):
                for seen in (0, len(body) // 2, len(body), len(body) + 50):  # grown, shrunk
                    with (
                        mock.patch.object(search, "CHUNK", chunk),
                        mock.patch.object(search, "SMALL", small),
                        mock.patch.object(search, "_size", return_value=seen),
                    ):
                        limits = search.Limits(per_file=10_000, total=10_000, signatures=0)
                        report = search.search(path, build("bytes", "61 62 61"), limits)
                    self.assertEqual([h["offset"] for h in report["hits"]], truth)

    def test_a_small_file_is_never_asked_for_a_whole_chunk(self) -> None:
        path = self.root / "small.txt"
        path.write_bytes(b"needle in 6 KB" + bytes(6000))
        asked = []

        class Watched:
            def __init__(self, fh):
                self.fh = fh

            def read(self, size):
                asked.append(size)
                return self.fh.read(size)

        run = search._Run(build("text", "needle"), search.Limits())
        with open(path, "rb") as fh:
            hits, dropped = search._scan(Watched(fh), run, 10, None, path.stat().st_size)
        self.assertEqual((len(hits), dropped), (1, None))
        self.assertEqual(asked, [search.SMALL])  # one read, far below the 8 MB chunk


class CacheTests(Case):
    def test_the_pins_are_parsed_once_per_version_of_their_file(self) -> None:
        pins = self.root / "tools.json"
        pins.write_text(json.dumps({"tools": {"a": 1}}), encoding="utf-8")
        with mock.patch.object(thirdparty, "MANIFEST", pins):
            first = thirdparty.manifest()
            with mock.patch.object(Path, "read_text", side_effect=AssertionError("read again")):
                self.assertIs(thirdparty.manifest(), first)
            pins.write_text(json.dumps({"tools": {"a": 1, "b": 2}}), encoding="utf-8")
            later = time.time() + 5
            os.utime(pins, (later, later))  # a changed file, whatever the clock's grain
            self.assertEqual(sorted(thirdparty.manifest()["tools"]), ["a", "b"])
        self.assertIn("tools", thirdparty.manifest())  # the real one again

    def test_files_are_counted_from_the_listings(self) -> None:
        (self.root / "a" / "b").mkdir(parents=True)
        for rel in ("top.txt", "a/one.bin", "a/b/two.bin", "a/b/three"):
            (self.root / rel).write_bytes(b"x")
        self.assertEqual(ws.count_files(self.root), 4)
        self.assertEqual(ws.count_files(self.root / "a" / "b"), 2)
        self.assertEqual(ws.count_files(self.root / "missing"), 0)
        with mock.patch.object(Path, "is_file", side_effect=AssertionError("asked per file")):
            self.assertEqual(ws.count_files(self.root), 4)


if __name__ == "__main__":
    unittest.main()
