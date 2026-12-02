"""'Change it in the app, then show me what changed' (doc 6.9, core/changes.py): a snapshot of
folders and registry keys, then what is different now, down to the byte ranges of a changed
file and the changed lines of a text file. Only the named places are read; the snapshot lives in
the workspace."""

from __future__ import annotations

import io
import json
import os
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helpers import tree_hashes
from viwo.contracts import ViwoError
from viwo.core import changes
from viwo.core import changes_registry as registry


class FolderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.app, self.ws = self.root / "app", self.root / "ws"
        (self.app / "cfg").mkdir(parents=True)
        (self.app / "cfg" / "settings.ini").write_text("limit=20\nname=demo\n", newline="\n")
        (self.app / "data.bin").write_bytes(bytes(4096))
        (self.app / "gone.txt").write_text("x")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_changed_setting_is_found_as_a_file_its_lines_and_its_bytes(self) -> None:
        taken = changes.snap(self.ws, "first", [self.app], [])
        self.assertEqual((taken["files"], taken["values"], taken["warnings"]), (3, 0, []))
        self.assertEqual(changes.diff(self.ws, "first")["files"], [])  # nothing changed yet
        before = tree_hashes(self.app)
        (self.app / "cfg" / "settings.ini").write_text("limit=128\nname=demo\n", newline="\n")
        data = bytearray(4096)
        data[100:102], data[3000] = b"AB", 7
        (self.app / "data.bin").write_bytes(bytes(data))
        (self.app / "gone.txt").unlink()
        (self.app / "new.txt").write_text("n")
        after = tree_hashes(self.app)
        found = {row["file"]: row for row in changes.diff(self.ws, "first")["files"]}
        self.assertEqual(tree_hashes(self.app), after)  # a diff only reads
        self.assertNotEqual(before, after)
        self.assertEqual({f: r["what"] for f, r in found.items()}, {
            "cfg/settings.ini": "changed", "data.bin": "changed",
            "gone.txt": "removed", "new.txt": "added"})  # fmt: skip
        self.assertEqual(found["cfg/settings.ini"]["lines"], ["-limit=20", "+limit=128"])
        self.assertEqual(found["data.bin"]["lines"], [])  # not text
        self.assertEqual(found["data.bin"]["ranges"], [
            {"offset": 100, "original": "00 00", "patched": "41 42"},
            {"offset": 3000, "original": "00", "patched": "07"}])  # fmt: skip

    def test_every_range_is_a_patch_that_turns_the_old_bytes_into_the_new(self) -> None:
        rng = random.Random(11)
        for _ in range(40):
            old = bytes(rng.randrange(256) for _ in range(rng.randint(1, 300)))
            new = bytearray(old)
            for _ in range(rng.randint(0, 6)):
                new[rng.randrange(len(new))] = rng.randrange(256)
            found, capped = changes.ranges(old, bytes(new))
            self.assertFalse(capped)
            rebuilt = bytearray(old)
            for r in found:
                was, now = bytes.fromhex(r["original"]), bytes.fromhex(r["patched"])
                self.assertEqual(bytes(rebuilt[r["offset"] : r["offset"] + len(was)]), was)
                rebuilt[r["offset"] : r["offset"] + len(now)] = now
            self.assertEqual(bytes(rebuilt), bytes(new))
        grown, _ = changes.ranges(b"abc", b"abXcd")  # another length: one range to the end
        self.assertEqual((grown[0]["offset"], grown[0]["resized"]), (2, [3, 5]))
        many, capped = changes.ranges(
            bytes(8000), bytes(range(1, 2)) * 1 + bytes(i % 2 for i in range(1, 8000))
        )
        self.assertTrue(len(many) <= changes.RANGES)

    def test_a_file_too_large_to_keep_is_said_and_names_are_checked(self) -> None:
        changes.snap(self.ws, "big", [self.app], [], keep_mb=0)
        (self.app / "data.bin").write_bytes(b"\x01" + bytes(4095))
        row = next(r for r in changes.diff(self.ws, "big")["files"] if r["file"] == "data.bin")
        self.assertEqual(row["why"], changes.NOT_KEPT)
        self.assertNotIn("ranges", row)
        for bad in ("", "../up", ".hidden", "a b"):
            with self.assertRaises(ViwoError):
                changes.snap(self.ws, bad, [self.app], [])
        with self.assertRaises(ViwoError) as none:
            changes.snap(self.ws, "x", [], [])
        self.assertEqual(none.exception.code, "invalid_request")
        with self.assertRaises(ViwoError) as missing:
            changes.snap(self.ws, "x", [self.root / "nope"], [])
        self.assertEqual(missing.exception.code, "not_found")
        with self.assertRaises(ViwoError) as unknown:
            changes.diff(self.ws, "never-taken")
        self.assertEqual(unknown.exception.code, "not_found")
        with self.assertRaises(ViwoError) as foreign:  # the app's own folder is no workspace
            changes.snap(self.app, "x", [self.app], [])
        self.assertEqual(foreign.exception.code, "refused")
        self.assertEqual([s["name"] for s in changes.names(self.ws)], ["big"])

    def test_cli_and_api(self) -> None:
        from viwo.api.handlers_changes import what_changed
        from viwo.cli import main

        def run(*argv: str) -> tuple[int, str]:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["--quiet", "changes", *argv, "--workspace", str(self.ws)])
            return code, out.getvalue()

        code, text = run("snap", "cli", "--folder", str(self.app))
        self.assertEqual(code, 0)
        self.assertIn("Snapshot cli: 3 file(s), 0 registry value(s)", text)
        (self.app / "cfg" / "settings.ini").write_text("limit=128\nname=demo\n", newline="\n")
        code, text = run("diff", "cli")
        self.assertIn("-limit=20", text)
        self.assertIn("1 file(s), 0 registry value(s) differ", text)
        self.assertIn("cli", run("list")[1])
        self.assertEqual(run("diff")[0], 2)  # no name
        app = SimpleNamespace(workspace=self.ws)
        body = {"action": "snap", "name": "api", "folders": str(self.app)}
        self.assertEqual(what_changed(app, body)["files"], 3)
        (self.app / "new.txt").write_text("n")
        self.assertEqual(
            what_changed(app, {"action": "diff", "name": "api"})["files"][0]["what"], "added"
        )
        self.assertEqual(len(what_changed(app, {})["snapshots"]), 2)
        self.assertFalse(what_changed(app, {**body, "folders": "relative/path"})["success"])
        self.assertFalse(what_changed(app, {"action": "explode"})["success"])


class RegistryTests(unittest.TestCase):
    def test_values_added_removed_and_changed(self) -> None:
        before = {"A": {"type": 1, "data": "1"}, "B": {"type": 4, "data": "20"}}
        after = {"B": {"type": 4, "data": "128"}, "Sub\\C": {"type": 1, "data": "x"}}
        rows = registry.difference(before, after)
        got = [(r["value"], r["what"], r["old"], r["new"]) for r in rows]
        self.assertEqual(got[0], ("A", "removed", "1", ""))
        self.assertEqual(got[1], ("B", "changed", "20", "128"))
        self.assertEqual(got[2:], [("Sub\\C", "added", "", "x")])

    def test_no_registry_off_windows_is_said(self) -> None:
        with mock.patch.object(registry.sys, "platform", "linux"):
            with self.assertRaises(ViwoError) as err:
                registry.read("HKCU\\Software\\X")
        self.assertEqual(err.exception.code, "unavailable")

    @unittest.skipUnless(sys.platform == "win32", "the Windows registry")
    def test_a_real_key_tree_is_snapshotted_and_its_change_found(self) -> None:
        import winreg

        path = f"Software\\ViWoTest-{os.getpid()}"
        with tempfile.TemporaryDirectory() as tmp:
            try:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + "\\Net") as key:
                    winreg.SetValueEx(key, "MaxConnections", 0, winreg.REG_DWORD, 20)
                    winreg.SetValueEx(key, "Blob", 0, winreg.REG_BINARY, b"\x01\x02")
                taken = changes.snap(Path(tmp) / "ws", "reg", [], [f"HKCU\\{path}"])
                self.assertEqual(taken["values"], 2)
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER, path + "\\Net", 0, winreg.KEY_WRITE
                ) as key:
                    winreg.SetValueEx(key, "MaxConnections", 0, winreg.REG_DWORD, 128)
                found = changes.diff(Path(tmp) / "ws", "reg")["values"]
                self.assertEqual(
                    [(v["value"], v["old"], v["new"]) for v in found],
                    [("Net\\MaxConnections", "20", "128")],
                )
                saved = json.loads(
                    next((Path(tmp) / "ws" / ".changes" / "reg").glob("diff-*.json")).read_text()
                )
                self.assertEqual(saved["values"], found)
            finally:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path + "\\Net")
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        with self.assertRaises(ViwoError) as err:
            registry.read("HKCU\\Software\\ViWo-no-such-key-ever")
        self.assertEqual(err.exception.code, "not_found")
        with self.assertRaises(ViwoError):
            registry.read("HKXX\\Software")


if __name__ == "__main__":
    unittest.main()
