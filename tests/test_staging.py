"""Staging folders under the temp root (core/staging.py): a run owns the one it makes and removes
it at its end; the folders a killed run left are removed by the next run and named, while a
folder a living process owns, or one too fresh to judge, is never touched."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import make_game, runtime
from viwo.contracts import CancelToken, ExtractionRequest
from viwo.core import staging
from viwo.core.pipeline.runner import extract

DEAD = 2**22 + 4321  # no such process


def left(root: Path, name: str, owner: int | None, age: float = 0.0) -> Path:
    folder = root / name
    (folder / "unpack").mkdir(parents=True)
    (folder / "unpack" / "big.bin").write_bytes(b"\0" * (2 << 20))
    if owner is not None:
        folder.with_name(name + staging.OWNER).write_text(str(owner), encoding="ascii")
    if age:
        past = time.time() - age
        os.utime(folder, (past, past))
    return folder


class StagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.said: list[str] = []
        self.sink = lambda e: self.said.append(e.message)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_dead_owners_folder_goes_and_is_named_with_its_size(self) -> None:
        dead = left(self.root, "viwo-20260101-0001-abc", DEAD)
        removed = staging.sweep(self.root, self.sink)
        self.assertEqual(removed, [dead.name])
        self.assertFalse(dead.exists())
        self.assertEqual(list(self.root.iterdir()), [])  # its owner record went with it
        self.assertEqual(
            self.said, [f"Removed the staging folder a stopped run left: {dead.name} (2 MB)"]
        )

    def test_a_living_owner_and_a_fresh_unowned_folder_are_left_alone(self) -> None:
        mine = left(self.root, "viwo-mine", os.getpid())
        with mock.patch.object(staging, "pid_alive", return_value=True):
            other = left(self.root, "viwo-other", DEAD)  # owned by another, running process
            fresh = left(self.root, "viwo-fresh", None)  # no record yet: just made
            foreign = left(self.root, "not-ours", DEAD)  # another program's folder in temp
            self.assertEqual(staging.sweep(self.root, self.sink), [])
        self.assertTrue(all(f.is_dir() for f in (mine, other, fresh, foreign)))
        self.assertEqual(self.said, [])

    def test_an_unowned_folder_counts_as_left_behind_after_the_grace(self) -> None:
        old = left(self.root, "viwo-old", None, age=staging.GRACE + 60)
        left(self.root, "viwo-bad-record", None).with_name(
            "viwo-bad-record" + staging.OWNER
        ).write_text("not a pid", encoding="ascii")  # unreadable owner: judged by age, kept
        self.assertEqual(staging.sweep(self.root, self.sink), [old.name])
        self.assertTrue((self.root / "viwo-bad-record").is_dir())

    def test_a_folder_that_cannot_be_removed_is_said_and_kept_for_the_next_run(self) -> None:
        stuck = left(self.root, "viwo-stuck", DEAD)
        with mock.patch.object(staging.shutil, "rmtree"):
            self.assertEqual(staging.sweep(self.root, self.sink), [])
        self.assertIn("could not be removed", self.said[0])
        self.assertTrue(stuck.with_name(stuck.name + staging.OWNER).is_file())  # still judged

    def test_make_owns_and_drop_leaves_nothing(self) -> None:
        orphan = self.root / ("viwo-gone" + staging.OWNER)
        orphan.write_text("1", encoding="ascii")  # the record of a folder already removed
        work = staging.make(self.root / "t", "viwo-job-", self.sink)
        self.assertEqual(staging._owner(work), os.getpid())
        self.assertFalse(staging.left_behind(work))
        staging.drop(work)
        self.assertEqual(list((self.root / "t").iterdir()), [])
        staging.sweep(self.root, self.sink)
        self.assertFalse(orphan.exists())

    def test_an_extraction_clears_what_a_killed_run_left_and_says_so(self) -> None:
        rt = runtime(self.root, "[plugins]\ngeneric = on\n")
        dead = left(rt.temp_root, "viwo-20260101-000000-0001-dead", DEAD)
        game = make_game(self.root)
        request = ExtractionRequest(game_path=str(game), workspace=str(self.root / "ws"))
        extract(rt, request, "job-1", self.sink, CancelToken())
        self.assertFalse(dead.exists())
        self.assertTrue(any(dead.name in line for line in self.said), self.said[:6])
        self.assertEqual([p.name for p in rt.temp_root.iterdir() if p.name.startswith("viwo-")], [])


if __name__ == "__main__":
    unittest.main()
