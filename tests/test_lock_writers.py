"""L3: every command and route that changes a workspace (or a patched copy) holds its lock
(doc 4.3, 12.3), in the CLI as in the server: while another ViWo process holds the lock, each
answers `busy` naming the lock file and changes nothing; what only reads (a plan, a survey, a
search, the status) runs. An owner that is gone does not block, and no lock file ever lands in
a folder ViWo did not make."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import runtime, tree_hashes, write_ini
from tests.test_cli import run
from tests.test_sanitizer import make_workspace
from viwo import cli
from viwo.api import app as app_module
from viwo.api.handlers import GET, POST
from viwo.cli import EXIT
from viwo.core import workspace
from viwo.core.capture import CaptureRequest, _prepare

HOLD = """import sys, time
from pathlib import Path
from viwo.core.workspace import workspace_lock
with workspace_lock(Path(sys.argv[1])):
    print("held", flush=True)
    time.sleep(120)
"""


def hold(folder: Path) -> subprocess.Popen:
    """Another ViWo process holding `folder`'s lock until it is killed (the lock file stays)."""
    child = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(folder)], stdout=subprocess.PIPE, text=True
    )
    if child.stdout.readline().strip() != "held":
        child.kill()
        raise AssertionError("the holder did not take the lock")
    return child


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ini = str(write_ini(self.root))
        self.ws = make_workspace(self.root)
        self.game = self.root / "game"
        self.game.mkdir()
        (self.game / "Game.exe").write_bytes(b"MZ" + bytes(64))
        self.rt = runtime(self.root)  # booted once: every command below runs on it

    def holding(self, folder: Path) -> subprocess.Popen:
        child = hold(folder)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child

    def cli(self, *argv: str) -> tuple[int, dict]:
        with mock.patch.object(cli, "boot_for_cli", return_value=self.rt):
            code, out, _ = run(["--json", "--ini", self.ini, *argv])
        return code, json.loads(out)


class CliTests(Base):
    def test_writers_are_busy_and_readers_run_while_another_process_holds_the_lock(self):
        before = tree_hashes(self.ws, skip_reserved=True)
        code, env = self.cli("sanitize", str(self.ws))  # a plan, while nothing holds it
        token = env["data"]["planId"]
        copy = self.root / "copy"
        copy.mkdir()
        (copy / ".viwo-patched").mkdir()
        self.holding(self.ws)
        self.holding(copy)
        lock = str(self.ws / workspace.LOCK_FILE)
        game, ws, cp = str(self.game), str(self.ws), str(copy)
        mod = str(self.root / "m.zip")
        writers = {
            "sanitize --apply": ("sanitize", ws, "--apply"),
            "sanitize --undo": ("sanitize", ws, "--undo", token),
            "repack": ("repack", ws, "--out", str(self.root / "out")),
            "capture": ("capture", game, "--exe", f"{game}/Game.exe", "--workspace", ws),
            "analyze": ("analyze", game, "--target", "x", "--workspace", ws),
            "patch": ("patch", game, str(self.root / "p.json"), "--out", cp),
            "mod apply": ("mod", "apply", game, mod, "--copy", cp),
            "mod pack": ("mod", "pack", game, mod, "--copy", cp),
        }
        for name, argv in writers.items():
            with self.subTest(name):
                code, env = self.cli(*argv)
                self.assertEqual((code, env["error"]["code"]), (1, "busy"), env)
                self.assertIn("another ViWo process, which still runs", env["error"]["message"])
                self.assertTrue(env["error"]["hint"].endswith("lock"), env["error"]["hint"])
        self.assertIn(lock, self.cli(*writers["sanitize --apply"])[1]["error"]["hint"])
        readers = {  # each runs: its answer is its own, never busy
            "sanitize (plan)": (("sanitize", ws), None),
            "repack --plan": (("repack", ws, "--plan"), "not_found"),  # no run record here
            "survey": (("survey", game), None),
            "search": (("search", ws, "--text", "remap"), None),
        }
        for name, (argv, want) in readers.items():
            with self.subTest(name):
                code, env = self.cli(*argv)
                self.assertEqual((env["error"] or {}).get("code"), want, env)
        self.assertEqual(tree_hashes(self.ws, skip_reserved=True), before)  # nothing changed

    def test_a_lock_whose_owner_is_gone_does_not_block(self):
        child = self.holding(self.ws)
        child.kill()
        child.wait()
        self.assertTrue((self.ws / workspace.LOCK_FILE).is_file())  # left behind by the kill
        code, env = self.cli("sanitize", str(self.ws), "--apply")
        self.assertEqual(code, 0, env)
        self.assertGreater(env["data"]["applied"]["applied"], 0)
        self.assertFalse((self.ws / workspace.LOCK_FILE).exists())  # taken over, then released

    def test_no_lock_file_lands_in_a_folder_viwo_did_not_make(self):
        mine = self.root / "mine"
        mine.mkdir()
        (mine / "keep.txt").write_text("x")
        code, env = self.cli("sanitize", str(mine), "--apply")
        self.assertEqual((code, env["error"]["code"]), (EXIT["refused"], "refused"))
        game, cp = str(self.game), str(self.game / "copy")
        code, env = self.cli("patch", game, str(self.root / "p.json"), "--out", cp)
        self.assertEqual((code, env["error"]["code"]), (EXIT["refused"], "refused"))
        self.assertEqual([p.name for p in mine.iterdir()], ["keep.txt"])
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), ["Game.exe"])


class CaptureTests(Base):
    def test_a_capture_takes_a_folder_that_holds_only_its_own_lock(self):
        fresh = self.root / "fresh"
        req = CaptureRequest(self.game, self.game / "Game.exe", fresh, confirmed=True)
        with workspace.workspace_lock(fresh):
            _prepare(self.rt, req)  # the lock's dot-folder is ViWo's: no "not a ViWo workspace"
        self.assertTrue((fresh / ".viwo-workspace").is_file())


class ServerTests(Base):
    def test_cleanup_apply_and_undo_are_busy_and_the_plans_run(self):
        app = app_module.App(self.rt)
        app.set_workspace(self.ws)
        plan = POST["/api/sanitizer/plan"](app, {})
        self.holding(self.ws)
        again = POST["/api/sanitizer/plan"](app, {})  # a plan only reads: it runs
        self.assertTrue(again["success"], again)
        self.assertTrue(GET["/api/status"](app, {})["success"])
        repack_plan = POST["/api/repack"](app, {"plan": True})
        self.assertNotEqual(repack_plan.get("code"), "busy", repack_plan)
        for route, body in (
            ("/api/sanitizer/apply", {"planId": plan["planId"], "accept": "all"}),
            ("/api/sanitizer/undo", {"undoToken": plan["planId"]}),
            ("/api/trash", {"folder": "png"}),
            ("/api/clear-trash", {}),
            ("/api/sort-trash", {"path": "png/ok.png"}),
            ("/api/repack", {"out": str(self.root / "out")}),
        ):
            with self.subTest(route):
                answer = POST[route](app, body)
                self.assertEqual(answer.get("code"), "busy", answer)
                self.assertIn(str(self.ws / workspace.LOCK_FILE), answer["hint"])
        self.assertTrue((self.ws / "png" / "copy.png").is_file())  # nothing was applied


if __name__ == "__main__":
    unittest.main()
