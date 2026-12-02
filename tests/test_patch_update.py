"""Patch sets after a game update (doc 18.8 UPDATE, core/patch_update.py): a patched copy
remembers what was applied; when the game changes, the status says so, each patch is found again
by its pattern (same, moved or lost), and the update rebuilds the copy and applies the sets again,
or writes nothing when one patch is lost."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tests.helpers import runtime, tree_hashes
from tests.test_patchsets import make_pe
from viwo.contracts import ViwoError
from viwo.core import patch_update, patchsets
from viwo.core.roundtrip import MARKER

SET = {
    "schema": 1,
    "title": "skip the check",
    "patches": [{"file": "G.exe", "rva": "0x1010", "original": "74 05", "patched": "EB 05"}],
}


class PatchUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rt = runtime(self.root, "[plugins]\ngeneric = on\n")
        self.game, self.copy = self.root / "game", self.root / "copy"
        self.game.mkdir()
        make_pe(self.game / "G.exe")
        self.set_path = self.root / "skip.patch.json"
        self.set_path.write_text(json.dumps(SET))
        patchsets.apply(self.rt, self.game, self.set_path, self.copy)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _update_the_game(self, lose: bool = False) -> None:
        """The next version: 16 bytes of new code before the patched place (it moves), or the
        patched place rewritten (the pattern is gone)."""
        data = bytearray((self.game / "G.exe").read_bytes())
        if lose:
            data[0x200:0x260] = bytes(0x60)
        else:
            data[0x200:0x3F0] = b"\xcc" * 16 + data[0x200:0x3E0]
        (self.game / "G.exe").write_bytes(bytes(data))

    def test_a_copy_remembers_its_sets_and_knows_the_game_it_was_made_for(self) -> None:
        log = json.loads((self.copy / MARKER / patch_update.LOG).read_text())
        self.assertEqual(
            [(e["set"], e["offsets"], e["noPattern"]) for e in log], [("skip", [0x210], 0)]
        )
        now = patch_update.status(self.game, self.copy)
        self.assertEqual((now["changed"], now["sets"][0]["state"]), (False, "current"))
        patchsets.apply(self.rt, self.game, self.set_path, self.copy)  # again: one entry, not two
        self.assertEqual(len(patch_update.applied(self.copy)), 1)

    def test_a_moved_patch_is_found_and_the_copy_is_rebuilt_and_patched(self) -> None:
        self._update_the_game()
        changed = patch_update.status(self.game, self.copy)
        self.assertEqual(changed["sets"][0], {
            "set": "skip", "applied": changed["sets"][0]["applied"],
            "state": "game changed", "changed": ["G.exe"]})  # fmt: skip
        before = tree_hashes(self.copy)
        planned = patch_update.plan_update(self.rt, self.game, self.copy)
        row = planned["sets"][0]["patches"][0]
        self.assertEqual((row["state"], row["was"], row["now"]), ("moved", 0x210, 0x220))
        self.assertEqual((planned["ok"], planned["moved"], planned["lost"]), (True, 1, 0))
        self.assertEqual(tree_hashes(self.copy), before)  # a plan writes nothing
        said = []
        done = patch_update.update(self.rt, self.game, self.copy, lambda e: said.append(e.message))
        self.assertTrue(done["verified"])
        self.assertEqual((self.copy / "G.exe").read_bytes()[0x220:0x222], b"\xeb\x05")
        self.assertEqual((self.game / "G.exe").read_bytes()[0x220:0x222], b"\x74\x05")  # read
        self.assertIn(patch_update.REBUILT, said)
        after = patch_update.status(self.game, self.copy)
        self.assertEqual(
            (after["changed"], patch_update.applied(self.copy)[0]["offsets"]), (False, [0x220])
        )

    def test_a_lost_patch_stops_the_update_and_nothing_is_written(self) -> None:
        self._update_the_game(lose=True)
        before = tree_hashes(self.copy)
        planned = patch_update.plan_update(self.rt, self.game, self.copy)
        self.assertEqual((planned["ok"], planned["lost"]), (False, 1))
        self.assertTrue(planned["sets"][0]["patches"][0]["why"])  # the reason is said
        with self.assertRaises(ViwoError) as err:
            patch_update.update(self.rt, self.game, self.copy)
        self.assertEqual(err.exception.code, "failed")
        self.assertIn("nothing was written", err.exception.hint)
        self.assertEqual(tree_hashes(self.copy), before)

    def test_an_older_copy_and_a_copy_with_no_set_are_said(self) -> None:
        (self.copy / MARKER / patch_update.LOG).unlink()  # made before sets were recorded
        old = patch_update.status(self.game, self.copy)
        self.assertEqual((old["sets"][0]["state"], old["changed"]), ("unknown", True))
        self.assertTrue(patch_update.plan_update(self.rt, self.game, self.copy)["ok"])
        (self.root / "bare" / MARKER).mkdir(parents=True)
        for call in (patch_update.status, lambda g, c: patch_update.plan_update(self.rt, g, c)):
            with self.assertRaises(ViwoError) as err:
                call(self.game, self.root / "bare")
            self.assertEqual(err.exception.code, "not_found")

    def test_cli_status_plan_and_update(self) -> None:
        from viwo.cli import main

        def run(*flags: str) -> tuple[int, dict]:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    ["--json", "--quiet", "patch", str(self.game), *flags, "--out", str(self.copy)]
                )
            return code, json.loads(out.getvalue())

        code, env = run("--status")
        self.assertEqual((code, env["data"]["changed"]), (0, False))
        self._update_the_game()
        code, env = run("--update", "--plan")
        self.assertEqual((code, env["data"]["moved"]), (0, 1))
        code, env = run("--update")
        self.assertEqual((code, env["data"]["applied"], env["data"]["verified"]), (0, 1, True))
        self.assertEqual(env["warnings"], [])
        code, env = run()  # neither a set nor a flag
        self.assertEqual((code, env["error"]["code"]), (2, "invalid_request"))

    def test_api_status_plan_and_update(self) -> None:
        from types import SimpleNamespace

        from viwo.api.handlers_tools import apply_patch_set

        app = SimpleNamespace(
            rt=self.rt, locked_job=lambda kind, out, fn, game=None: fn(None, None)
        )
        body = {"gamePath": str(self.game), "out": str(self.copy)}
        self.assertFalse(apply_patch_set(app, {**body, "status": True})["changed"])
        self._update_the_game()
        planned = apply_patch_set(app, {**body, "update": True, "plan": True})
        self.assertEqual((planned["moved"], planned["patches"][0]["state"]), (1, "moved"))
        done = apply_patch_set(app, {**body, "update": True})
        self.assertTrue(done["success"] and done["verified"], done)
        missing = apply_patch_set(app, {"gamePath": str(self.game), "status": True})
        self.assertEqual((missing["success"], missing["code"]), (False, "not_found"))


if __name__ == "__main__":
    unittest.main()
