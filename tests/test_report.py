"""The workspace report (doc 6.8, core/report.py): what the newest extraction found, which files
can go back into the game and how, which are one way and why, what stopped. Built from a real
extraction of the test game; the CLI and the API answer the same data and save the same text."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from tests.helpers import make_game, runtime
from viwo.contracts import CancelToken, ExtractionRequest, ViwoError
from viwo.contracts import workspace as ws
from viwo.core import report
from viwo.core.pipeline.runner import extract
from viwo.core.report_text import text


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rt = runtime(self.root, "[plugins]\ngeneric = on\n")
        self.game = make_game(self.root)
        self.ws = self.root / "ws"
        request = ExtractionRequest(game_path=str(self.game), workspace=str(self.ws))
        extract(self.rt, request, "job-1", lambda e: None, CancelToken())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_what_came_out_what_goes_back_and_what_stopped(self) -> None:
        data = report.build(self.rt, self.ws)
        self.assertEqual((data["game"], data["gameThere"]), (str(self.game), True))
        self.assertEqual(data["found"]["files"], sum(data["found"]["byType"].values()))
        groups = data["editable"]
        self.assertEqual(groups["png"]["back"], 1)  # the loose file
        self.assertIn("a loose game file, replaced in the patched copy", groups["png"]["how"])
        self.assertEqual(groups["txt"]["back"], 1)  # a member of outer.zip, which has a packer
        self.assertIn("pack.zip", next(iter(groups["txt"]["how"])))
        every = sum(g["back"] + g["oneWay"] for g in groups.values())
        self.assertEqual(every, data["found"]["files"])  # each workspace file is counted once
        self.assertTrue(any("leads out of the folder" in wall for wall in data["walls"]))

    def test_a_file_with_no_way_back_is_one_way_with_its_reason(self) -> None:
        added = {"path": "txt/list.txt", "kind": "export", "origin": "export:tool:list.txt"}
        with open(self.ws / ws.PROVENANCE_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(added) + "\n")
        group = report.build(self.rt, self.ws)["editable"]["txt"]
        self.assertEqual(group["why"], {"export file: writing it back is not supported": 1})
        self.assertEqual(group["oneWay"], 1)

    def test_the_text_says_each_reason_once_with_its_count(self) -> None:
        shown = text(report.build(self.rt, self.ws))
        for heading in ("# ViWo report", "## What came out", "## What you can change",
                        "## What can be read as code or patched",
                        "## What the run said, and what stopped"):  # fmt: skip
            self.assertEqual(shown.count(heading + "\n"), 1, heading)
        self.assertIn("can go back into the game", shown)
        self.assertNotIn("None", shown)

    def test_write_saves_the_text_beside_the_data_and_a_gone_game_is_said(self) -> None:
        done = report.write(self.rt, self.ws)
        saved = Path(done["report"])
        self.assertEqual(saved.parent, self.ws / ".reports")
        self.assertEqual(saved.read_text(encoding="utf-8"), text(done))
        self.assertEqual(json.loads(saved.with_suffix(".json").read_text())["game"], done["game"])
        self.game.rename(self.root / "moved")  # the game left: said, never a crash
        gone = report.build(self.rt, self.ws)
        self.assertFalse(gone["gameThere"])
        self.assertIn("not there any more", text(gone))
        self.assertEqual(sum(g["back"] for g in gone["editable"].values()), 0)  # nothing to copy

    def test_no_run_record_is_not_found(self) -> None:
        (self.root / "empty").mkdir()
        with self.assertRaises(ViwoError) as err:
            report.build(self.rt, self.root / "empty")
        self.assertEqual(err.exception.code, "not_found")

    def test_cli_and_api_answer_the_same_report(self) -> None:
        from viwo.api.handlers_report import workspace_report
        from viwo.cli import main

        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--json", "--quiet", "report", str(self.ws), "--no-save"])
        envelope = json.loads(out.getvalue())
        self.assertEqual((code, envelope["ok"]), (0, True))
        self.assertNotIn("report", envelope["data"])  # --no-save: nothing written
        self.assertFalse((self.ws / ".reports").exists())
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--quiet", "static", "report", str(self.ws)])
        self.assertEqual(code, 0)
        self.assertIn("## What you can change", out.getvalue())
        self.assertIn("Saved: ", out.getvalue())
        self.assertEqual(main(["--quiet", "report", str(self.root / "nope")]), 1)
        app = SimpleNamespace(rt=self.rt, workspace=self.ws, locked=lambda fn: fn())
        res = workspace_report(app, {})
        self.assertTrue(res["success"])
        self.assertEqual(res["text"], Path(res["report"]).read_text(encoding="utf-8"))
        self.assertEqual(res["editable"].keys(), envelope["data"]["editable"].keys())


if __name__ == "__main__":
    unittest.main()
