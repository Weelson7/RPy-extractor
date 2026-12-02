"""L3: a held isolation session across processes (doc 11.8). Properties: a guest taken down on
purpose (a rollback that powers it off and starts it again, from any process) is not an end to
whoever holds the session or rejoins it; the holder ends only when the guest really ended or the
user stopped it, and then leaves nothing behind (the guest closed, the record gone), never
touching a newer session's record; two processes tidying the same files never raise. No real VM
runs: a fake session stands in."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helpers import runtime
from tests.test_isolation import FakeSession
from viwo import cli_isolate
from viwo.contracts.errors import ViwoError
from viwo.contracts.patcher import Wall, WallReport
from viwo.contracts.types import Outcome, OutcomeKind
from viwo.core.isolation import patching, transit
from viwo.core.isolation import session as sessions


class HeldSession(FakeSession):
    """A fake guest: `alive` answers from a list (the last answer repeats), `close` is
    counted, `seen` keeps the take-downs under way while it rolls back."""

    def __init__(self, where: Path, alive=(True,), info=None) -> None:
        super().__init__()
        self.where, self.answers, self.info = where, list(alive), info or {"vm": "viwo-x"}
        self.closed, self.seen = 0, []
        self.left = WallReport()

    def alive(self) -> bool:
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def rollback(self, name: str) -> Outcome:
        self.seen = transit.active(self.where)
        return Outcome(OutcomeKind.OK)

    def record(self) -> dict:
        return dict(self.info)

    def close(self) -> None:
        self.closed += 1

    def wall(self) -> WallReport:
        return self.left


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.where = sessions.folder(self.ws)
        self.where.mkdir(parents=True)

    def _rt(self):
        (self.root / "rt").mkdir()
        return runtime(self.root / "rt")

    def _record(self, session: HeldSession, tier: str = "vbox") -> Path:
        path = self.where / "session.json"
        path.write_text(json.dumps({"tier": tier, **session.record()}), encoding="utf-8")
        return path


class TransitTests(Base):
    def test_a_take_down_is_marked_while_it_runs_and_only_then(self) -> None:
        self.assertEqual(transit.underway(self.where), "")
        with transit.down(self.where, "rollback"):
            self.assertEqual(transit.underway(self.where), "rollback")
        self.assertEqual(transit.active(self.where), [])
        self.assertFalse((self.where / "transit").exists())  # nothing left behind

    def test_the_mark_of_a_process_that_died_is_no_take_down(self) -> None:
        done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                              capture_output=True, text=True, check=True)  # fmt: skip
        mark = self.where / "transit" / "dead.json"
        mark.parent.mkdir()
        mark.write_text(json.dumps({"action": "rollback", "pid": int(done.stdout)}))
        self.assertEqual(transit.active(self.where), [])
        self.assertFalse(mark.exists())

    def test_drop_waits_for_a_deletion_another_process_runs(self) -> None:
        path = self.where / "session.json"
        path.write_text("{}")
        real = Path.unlink

        def racing(self_, missing_ok=False):  # the other process wins while we are refused
            real(self_)
            raise PermissionError(5, "Access is denied")

        with mock.patch.object(Path, "unlink", racing):
            self.assertTrue(transit.drop(path))
        self.assertFalse(path.exists())

    def test_a_file_that_cannot_be_removed_is_returned_to_be_said(self) -> None:
        path = self.where / "session.json"
        path.write_text("{}")
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(5, "denied")), \
                mock.patch.object(transit.time, "sleep"):  # fmt: skip
            left = sessions.forget(self.ws)
        self.assertEqual(left, [str(path)])

    def test_two_processes_forgetting_at_once_never_raise(self) -> None:
        errors: list[BaseException] = []
        for _ in range(20):
            for name in ("session.json", "journal.jsonl", "view.json"):
                (self.where / name).write_text("{}")
            go = threading.Barrier(2)

            def tidy() -> None:
                go.wait()
                try:
                    sessions.forget(self.ws)
                except BaseException as exc:  # noqa: BLE001 - the property under test
                    errors.append(exc)

            both = [threading.Thread(target=tidy) for _ in range(2)]
            [t.start() for t in both]
            [t.join() for t in both]
        self.assertEqual(errors, [])
        self.assertEqual(sorted(p.name for p in self.where.iterdir()), [])


class HoldTests(Base):
    def test_a_rollback_under_way_is_not_an_end(self) -> None:
        session = HeldSession(self.where, alive=(False,))
        with transit.down(self.where, "rollback"):  # another call powered the guest off
            self.assertTrue(sessions.held(session, self.ws))
        self.assertFalse(sessions.held(session, self.ws))

    def test_a_rollback_that_ended_between_the_two_looks_is_not_an_end(self) -> None:
        session = HeldSession(self.where, alive=(False, True))
        self.assertTrue(sessions.held(session, self.ws))

    def test_every_rollback_is_marked_whoever_runs_it(self) -> None:
        rt = self._rt()
        session = HeldSession(self.where)
        done = sessions._run(rt, session, self.ws, "rollback", {"name": "clean"})
        self.assertEqual(done["rollback"], "clean")
        self.assertEqual([m["action"] for m in session.seen], ["rollback"])
        journal = self.where / "journal.jsonl"
        session.seen = []
        with mock.patch.object(patching.guest, "present", return_value=False):
            patching._exited(
                session, {"pid": 1, "process": "game.exe", "modules": []}, ("pre", journal), print
            )
        self.assertEqual([m["action"] for m in session.seen], ["rollback"])  # a patch's own
        self.assertEqual(transit.active(self.where), [])

    def test_a_rejoin_during_a_take_down_is_busy_and_keeps_the_record(self) -> None:
        rt = self._rt()
        record = self._record(HeldSession(self.where))
        off = SimpleNamespace(reattach=lambda r, c: Outcome(OutcomeKind.UNAVAILABLE, error="off"))
        with mock.patch.object(sessions, "_backend", return_value=off):
            with transit.down(self.where, "rollback"):
                with self.assertRaises(ViwoError) as busy:
                    sessions._rejoin(rt, self.ws, None)
            self.assertEqual(busy.exception.code, "busy")
            self.assertIn("rollback", busy.exception.message)
            self.assertTrue(record.is_file())
            with self.assertRaises(ViwoError) as gone:  # no take-down: the guest has gone
                sessions._rejoin(rt, self.ws, None)
        self.assertEqual(gone.exception.code, "not_found")
        self.assertFalse(record.is_file())

    def test_the_holder_ends_with_the_guest_and_leaves_nothing(self) -> None:
        session = HeldSession(self.where, alive=(True, False))
        record = self._record(session)
        (self.where / "journal.jsonl").write_text("{}\n")
        with mock.patch.object(cli_isolate.time, "sleep"):
            out = cli_isolate._hold(session, self.ws)
        self.assertEqual(out, {"ended": "guest"})
        self.assertEqual(session.closed, 1)  # on VirtualBox: powered off and unregistered
        self.assertFalse(record.exists() or (self.where / "journal.jsonl").exists())

    def test_ctrl_c_closes_and_what_could_not_be_tidied_is_said(self) -> None:
        session = HeldSession(self.where, alive=(KeyboardInterrupt(),))
        session.left = WallReport(Wall.NOT_READY, "VBoxManage unregistervm: locked")
        self._record(session)
        out = cli_isolate._hold(session, self.ws)
        self.assertEqual(out["ended"], "user")
        self.assertIn("unregistervm: locked", out["warning"])

    def test_a_stop_from_elsewhere_ends_the_holder_which_tidies_what_is_left(self) -> None:
        session = HeldSession(self.where, alive=(False,))  # the record is gone already
        self.assertEqual(sessions.end(session, self.ws), [])
        self.assertEqual(session.closed, 1)  # closing twice is safe (an unregistered VM)

    def test_a_newer_sessions_record_is_never_touched(self) -> None:
        old = HeldSession(self.where, alive=(False,), info={"vm": "viwo-x", "since": 1})
        newer = self._record(HeldSession(self.where, info={"vm": "viwo-x", "since": 2}))
        self.assertEqual(sessions.end(old, self.ws), [])
        self.assertEqual(old.closed, 0)
        self.assertTrue(newer.is_file())


if __name__ == "__main__":
    unittest.main()
