"""L4: round trip (doc 18): extract -> edit -> repack into a patched copy -> verify."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.helpers import make_zip, runtime, tree_hashes
from tests.test_renpy import make_rpa
from viwo.contracts import CancelToken, ExtractionRequest, ViwoError
from viwo.core.pipeline.runner import extract
from viwo.core.roundtrip import MARKER, prepare_copy, repack
from viwo.plugins.renpy.rpa import read_index


class RoundTripTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rt = runtime(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def extract(self, game: Path) -> Path:
        ws = self.root / f"ws-{game.name}"
        extract(self.rt, ExtractionRequest(str(game), str(ws)), "j", lambda e: None, CancelToken())
        return ws

    def test_renpy_archive_member_and_loose_file(self) -> None:
        game = self.root / "vn"
        (game / "game").mkdir(parents=True)
        (game / "renpy").mkdir()
        make_rpa(
            game / "game" / "archive.rpa",
            {"images/bg.png": b"old-bg", "audio/a.ogg": b"keep"},
            prefix_len=2,
        )
        (game / "game" / "script.rpy").write_text("label start:\n")
        before = tree_hashes(game)
        ws = self.extract(game)
        (ws / "png" / "bg.png").write_bytes(b"NEW-BG")
        (ws / "rpy" / "script.rpy").write_text("label start:\n    'edited'\n")
        plan = repack(self.rt, ws, None, apply=False, mode="overwrite")
        self.assertEqual(
            [(p["container"], p["slot"], p["mode"]) for p in plan["plan"]],
            [("", "override", "overwrite"), ("game/archive.rpa", "pack.rpa", "overwrite")],
        )
        modded = self.root / "modded"  # the default: Ren'Py reads game/ before its archives
        mod = repack(self.rt, ws, modded)
        self.assertEqual(
            [(p["slot"], p["mode"], p["members"]) for p in mod["plan"]],
            [
                ("override", "overwrite", ["game/script.rpy"]),
                ("override", "mod", ["game/images/bg.png"]),
            ],
        )
        self.assertTrue(mod["verified"], mod)
        self.assertEqual((modded / "game" / "images" / "bg.png").read_bytes(), b"NEW-BG")
        archive = (game / "game" / "archive.rpa").read_bytes()
        self.assertEqual((modded / "game" / "archive.rpa").read_bytes(), archive)  # untouched
        out = self.root / "patched"
        report = repack(self.rt, ws, out, mode="overwrite")
        self.assertTrue(report["verified"], report)
        with open(out / "game" / "archive.rpa", "rb") as fh:
            index = read_index(fh)
            fh.seek(index["audio/a.ogg"][0][0])
            self.assertEqual(fh.read(4), b"keep")  # untouched member intact
        self.assertIn("'edited'", (out / "game" / "script.rpy").read_text())
        self.assertEqual(tree_hashes(game), before)  # the original is never written
        self.assertTrue((out / MARKER / "report.json").is_file())
        self.assertTrue(repack(self.rt, ws, out, mode="overwrite")["verified"])  # rebuilt again

    def test_zip_container_and_target_rules(self) -> None:
        game = self.root / "love"
        game.mkdir()
        make_zip(game / "data.zip", {"sprites/hero.png": b"hero", "main.lua": b"print()"})
        ws = self.extract(game)
        (ws / "lua" / "main.lua").write_bytes(b"print('mod')")
        report = repack(self.rt, ws, self.root / "out")
        self.assertTrue(report["verified"], report)
        with zipfile.ZipFile(self.root / "out" / "data.zip") as z:
            self.assertEqual(
                (z.read("main.lua"), z.read("sprites/hero.png")), (b"print('mod')", b"hero")
            )
        busy = self.root / "busy"
        busy.mkdir()
        (busy / "mine.txt").write_text("user data")
        for target in (busy, game / "inside"):
            with self.assertRaises(ViwoError):
                repack(self.rt, ws, target)
        self.assertTrue((busy / "mine.txt").is_file())

    def test_http_plan_and_build(self) -> None:
        from viwo.api import app as app_module
        from viwo.api.handlers import POST

        game = self.root / "web"
        game.mkdir()
        make_zip(game / "data.zip", {"a.txt": b"a"})
        ws = self.extract(game)
        (ws / "txt" / "a.txt").write_bytes(b"b")
        app = app_module.App(self.rt)
        app.set_workspace(ws)
        plan = POST["/api/repack"](app, {"plan": True, "pluginOptions": {"nosuch": {"pin": "1"}}})
        self.assertEqual([p["slot"] for p in plan["plan"]], ["pack.zip"])
        self.assertEqual(plan["options"], {"nosuch": {"pin": "<secret>"}})  # unknown owner: all
        self.assertIn("option nosuch.pin: no such plugin loaded, not used", plan["warnings"])
        bad = POST["/api/repack"](app, {"plan": True, "pluginOptions": {"nosuch": "pin=1"}})
        self.assertEqual(bad["code"], "invalid_request")
        self.assertEqual(POST["/api/repack"](app, {})["code"], "invalid_request")
        built = POST["/api/repack"](app, {"out": str(self.root / "web-patched")})
        self.assertTrue(built["verified"] and built["jobId"], built)

    def test_patched_copy_has_no_links_no_partial_files_and_says_what_it_left_out(self) -> None:
        game = self.root / "g"
        (game / "data").mkdir(parents=True)
        (game / "data" / "a.bin").write_bytes(b"A" * 64)
        (game / "held.bin").write_bytes(b"H" * 64)
        try:
            os.symlink(game / "data" / "a.bin", game / "link.bin")
        except OSError:  # no symlink right on this Windows account: the rest still holds
            pass
        real_copy, events = shutil.copy2, []

        def flaky(src, dst, **kw):  # the antivirus cuts the read of held.bin half-way
            if Path(src).name == "held.bin":
                Path(dst).write_bytes(b"H" * 10)
                raise PermissionError(13, "held by another process")
            return real_copy(src, dst, **kw)

        with mock.patch("viwo.core.roundtrip.shutil.copy2", flaky):
            left = prepare_copy(self.rt, game, self.root / "copy", events.append, "t")
        copy = self.root / "copy"
        self.assertEqual([n.split(" ")[0] for n in left], ["held.bin"])
        self.assertFalse((copy / "held.bin").exists())  # no truncated file
        self.assertEqual((copy / "data" / "a.bin").read_bytes(), b"A" * 64)
        self.assertFalse(any(p.is_symlink() for p in copy.rglob("*")))  # nothing leads back
        warned = [e.message for e in events if e.level == "warn"]
        self.assertEqual(len(warned), 1)
        self.assertIn("held.bin", warned[0])
        (copy / "data" / "a.bin").write_bytes(b"edited")
        again = prepare_copy(self.rt, game, copy, None, "t", reuse=True)  # a copy is reused
        self.assertEqual((again, (copy / "data" / "a.bin").read_bytes()), ([], b"edited"))

    def test_nothing_edited_writes_nothing(self) -> None:
        game = self.root / "plain"
        game.mkdir()
        (game / "a.txt").write_text("a")
        ws = self.extract(game)
        report = repack(self.rt, ws, self.root / "never")
        self.assertEqual((report["edits"], report["plan"]), (0, []))
        self.assertFalse((self.root / "never").exists())


if __name__ == "__main__":
    unittest.main()
