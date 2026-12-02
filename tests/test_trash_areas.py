"""L3: one workspace trash (doc 4.3, SQC-MERGE-04). Every file under `.trash` (whole groups,
single files from SORT, CLEANUP and the merger, the loose files of earlier versions) is counted
in the status, restored to where it came from and deleted by DELETE and CLEAR TRASH; CLEANUP's
undo journal lets go of what left the trash another way, and that is said."""

from __future__ import annotations

import json
import random
import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from tests.helpers import runtime
from viwo.api.app import App
from viwo.api.handlers import GET, POST
from viwo.contracts import ViwoError
from viwo.contracts.workspace import count_files
from viwo.core import provenance, sanitizer
from viwo.core.curation import sorting, trash
from viwo.core.sanitizer_journal import JOURNAL, in_trash
from viwo.core.workspace import claim

FILES = (
    "png/01_run.png",
    "png/sub/02_run.png",
    "png/03_run.png",
    "txt/notes.txt",
    "wav/a.wav",
    "top.bin",
)


def workspace(root: Path) -> Path:
    """A workspace whose every file holds its own relative path (where it belongs)."""
    ws = root / "ws"
    for rel in FILES:
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(rel)
    claim(ws)
    provenance.add(ws, [{"path": rel, "member": rel} for rel in FILES])
    return ws


def on_disk(ws: Path) -> int:
    root = ws / ".trash"
    return count_files(root) if root.is_dir() else 0


def assets(ws: Path) -> Counter:
    """The asset files anywhere in the workspace (kept or trashed), by content."""
    return Counter(p.read_text() for p in ws.rglob("*") if p.is_file() and p.read_text() in FILES)


def at_home(ws: Path, rel: str) -> bool:
    return (ws / rel).is_file() and (ws / rel).read_text() == rel


def paths(ws: Path) -> set[str]:
    return {e["path"] for e in provenance.entries(ws)}


class MergerTrashTests(unittest.TestCase):
    def test_merger_inputs_are_counted_restored_to_their_place_and_followed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = workspace(Path(tmp))
            files = [ws.resolve() / "png/01_run.png", ws.resolve() / "png/sub/02_run.png"]
            self.assertEqual(trash.trash_files(ws, files + files[:1]), 2)  # repeats move once
            self.assertEqual(trash.trashed(ws), {"png": 2})
            status = trash.summary(ws)
            self.assertEqual((status["totalTrashed"], status["totalKept"]), (2, 3))
            self.assertIn(".trash/items/png/sub/02_run.png", paths(ws))  # provenance follows
            ok, message = trash.restore_group(ws, "png")
            self.assertTrue(ok, message)
            self.assertIn("restored 2 file(s) trashed one by one", message)
            self.assertTrue(at_home(ws, "png/01_run.png") and at_home(ws, "png/sub/02_run.png"))
            self.assertEqual((trash.trashed(ws), on_disk(ws)), ({}, 0))
            self.assertEqual(paths(ws), set(FILES))

    def test_the_flat_merger_area_of_earlier_versions_and_stray_files(self) -> None:
        """Loose files count under their type and go back where provenance still says they
        were (it was never told of the move), else into their type's folder."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = workspace(Path(tmp))
            legacy = ws / ".trash/merger"
            legacy.mkdir(parents=True)
            for rel in ("png/sub/02_run.png", "png/03_run.png"):
                shutil.move(str(ws / rel), str(legacy / Path(rel).name))
            (legacy / "zz.png").write_text("png/zz.png")  # provenance knows nothing of it
            shutil.move(str(ws / "wav/a.wav"), str(ws / ".trash/odd.wav"))
            self.assertEqual(trash.trashed(ws), {"png": 3, "wav": 1})
            self.assertEqual(trash.summary(ws)["totalTrashed"], on_disk(ws))
            ok, message = trash.restore_group(ws, "png")
            self.assertIn("restored 3 loose trashed file(s)", message)
            self.assertTrue(at_home(ws, "png/sub/02_run.png") and at_home(ws, "png/03_run.png"))
            self.assertEqual((ws / "png/zz.png").read_text(), "png/zz.png")
            self.assertEqual(
                trash.delete_group(ws, "wav"),
                (True, "Permanently deleted the trashed wav (1 files)"),
            )
            self.assertEqual((trash.trashed(ws), on_disk(ws)), ({}, 0))

    def test_a_file_trashed_from_the_top_level_is_restorable_and_deletable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = workspace(Path(tmp))
            sorting.trash_item(ws, "top.bin", [])
            self.assertEqual(trash.trashed(ws), {"top.bin": 1})
            self.assertTrue(trash.restore_group(ws, "top.bin")[0])
            self.assertTrue(at_home(ws, "top.bin"))
            sorting.trash_item(ws, "top.bin", [])
            self.assertTrue(trash.delete_group(ws, "top.bin")[0])
            self.assertEqual((trash.trashed(ws), on_disk(ws)), ({}, 0))


class OneTrashPropertyTests(unittest.TestCase):
    def test_what_the_status_counts_is_on_disk_and_every_key_empties(self) -> None:
        rng = random.Random(41)
        for case in range(20):
            with tempfile.TemporaryDirectory() as tmp:
                ws = workspace(Path(tmp))
                for _ in range(rng.randint(1, 6)):
                    self._one_trash_action(ws, rng)
                    self.assertEqual(sum(trash.trashed(ws).values()), on_disk(ws), case)
                before, rounds = assets(ws), 0
                while (counted := trash.trashed(ws)) and rounds < 20:  # RESTORE: newest version
                    self.assertEqual(sum(counted.values()), on_disk(ws), case)
                    for key in counted:
                        action = rng.choice([trash.restore_group, trash.delete_group])
                        ok, message = action(ws, key)
                        self.assertTrue(ok, (case, key, message))
                    rounds += 1
                self.assertEqual((trash.trashed(ws), on_disk(ws)), ({}, 0), case)
                self.assertTrue(assets(ws) <= before, case)  # restore moves, delete removes

    @staticmethod
    def _one_trash_action(ws: Path, rng: random.Random) -> None:
        files = sorting.asset_files(ws)
        kind = rng.choice(["sort", "group", "merger", "loose"])
        if kind == "group" and (kept := trash.kept(ws)):
            trash.trash_group(ws, rng.choice(sorted(kept)))
        elif files and kind == "sort":
            sorting.trash_item(ws, sorting.encode(ws.resolve(), rng.choice(files)), [])
        elif files and kind == "merger":
            trash.trash_files(ws, [p.resolve() for p in rng.sample(files, min(2, len(files)))])
        elif files:
            legacy = ws / ".trash/merger"
            legacy.mkdir(parents=True, exist_ok=True)
            src = rng.choice(files)
            shutil.move(str(src), str(legacy / f"{rng.randrange(10**6)}{src.suffix}"))


class CleanupHeldTests(unittest.TestCase):
    def cleaned(self, root: Path) -> tuple[Path, str]:
        ws = workspace(root)
        (ws / "txt/empty.txt").write_bytes(b"")
        (ws / "db").mkdir()
        (ws / "db/Thumbs.db").write_bytes(b"x" * 30)
        plan = sanitizer.plan(ws)
        done = sanitizer.apply(ws, plan["planId"])
        self.assertEqual(done["trashed"], 2)
        return ws, plan["planId"]

    def test_restore_and_delete_say_it_and_the_undo_does_the_rest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan = self.cleaned(Path(tmp))
            status = trash.summary(ws)
            self.assertEqual((status["totalTrashed"], status["cleanupUndo"]), (2, 2))
            ok, message = trash.restore_group(ws, "txt")
            self.assertIn(f"1 of them were trashed by CLEANUP {plan}", message)
            self.assertEqual(list(in_trash(ws)), [".trash/items/db/Thumbs.db"])
            self.assertEqual(trash.summary(ws)["cleanupUndo"], 1)
            undone = sanitizer.undo(ws, plan)
            self.assertEqual((undone["restored"], undone["notRestored"]), (1, []))
            self.assertTrue((ws / "db/Thumbs.db").is_file() and (ws / "txt/empty.txt").is_file())
            ws2, plan2 = self.cleaned(Path(tmp) / "second")
            ok, message = trash.delete_group(ws2, "db")
            self.assertIn("its UNDO no longer lists them", message)
            journal = json.loads((ws2 / JOURNAL / f"{plan2}.json").read_text(encoding="utf-8"))
            self.assertEqual(journal, [[".trash/items/txt/empty.txt", "txt/empty.txt"]])

    def test_clear_trash_through_the_api_says_what_it_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, plan = self.cleaned(root)
            trash.trash_files(ws, [ws.resolve() / "png/01_run.png"])
            app = App(runtime(root, "[startup]\nfeatures = extraction, sorting, merger\n"))
            app.set_workspace(ws)
            status = GET["/api/status"](app, {})
            self.assertEqual((status["totalTrashed"], status["cleanupUndo"]), (3, 2))
            self.assertEqual(status["trashed"], {"db": 1, "png": 1, "txt": 1})
            cleared = POST["/api/clear-trash"](app, {})
            self.assertEqual(cleared["cleared"], 3)
            self.assertIn(
                "Deleted 3 trashed file(s); 2 of them were trashed by CLEANUP", cleared["message"]
            )
            self.assertEqual((cleared["summary"]["totalTrashed"], on_disk(ws)), (0, 0))
            self.assertTrue(
                any("[WORKSPACE] [CLEAR] Deleted 3 file(s)" in line for line in app.logs())
            )
            with self.assertRaises(ViwoError):
                sanitizer.undo(ws, plan)  # nothing left for it: said as not_found


if __name__ == "__main__":
    unittest.main()
