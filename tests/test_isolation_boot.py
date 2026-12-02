"""Tier 2 (QEMU, doc 11.8): telling "QEMU is still starting" from "another client holds the
channel" from "QEMU is gone", on the boot path and on a rejoin, for QMP and the gdbstub; and a
start that fails after the launch leaves no QEMU and no record. Loopback stand-ins (the real wire
protocol) and a stand-in qemu-system-x86_64 that is slow to greet or exits while starting."""

from __future__ import annotations

import socket
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import runtime
from tests.test_isolation_tiers import FakeGdbStub, FakeQmp
from viwo.contracts.errors import ViwoError
from viwo.contracts.patcher import PatchTarget
from viwo.contracts.types import OutcomeKind
from viwo.core.context import core_context
from viwo.core.isolation import qemu, qmp
from viwo.core.isolation import session as sessions
from viwo.core.isolation.gdb import GdbBusy, GdbClient
from viwo.core.isolation.qemu_session import QemuSession
from viwo.os import loopback_peers, pid_alive

HOST = "127.0.0.1"

# A stand-in QEMU: lists TCG, else listens on its -qmp port, stays silent `delay` seconds (still
# starting), then either exits ("exit") or serves QMP until `quit`; it ends itself after 120 s.
FAKE_QEMU = """#!{python}
import json, os, socket, sys, time
argv = sys.argv[1:]
if "help" in argv:
    print("Accelerators: tcg")
    sys.exit(0)
here = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(here, "pid.txt"), "w").write(str(os.getpid()))
spec = argv[argv.index("-qmp") + 1]
srv = socket.socket()
srv.bind(("127.0.0.1", int(spec.split(",")[0].rsplit(":", 1)[1])))
srv.listen(1)
time.sleep({delay})
if "{mode}" == "exit":
    sys.exit(3)
srv.settimeout(120)
end = time.time() + 120
def serve(conn):
    conn.sendall(b'{{"QMP": {{"version": {{}}}}}}\\n')
    buf = b""
    while True:
        chunk = conn.recv(4096)
        if not chunk:
            return
        buf += chunk
        while b"\\n" in buf:
            line, _, buf = buf.partition(b"\\n")
            conn.sendall(b'{{"return": {{}}}}\\n')
            if json.loads(line)["execute"] == "quit":
                sys.exit(0)
while time.time() < end:
    conn, _ = srv.accept()
    try:
        serve(conn)
    except OSError:  # a client that left: QEMU serves the next one, as here
        pass
    conn.close()
"""


class LateQmp(FakeQmp):
    """The QMP stand-in, silent for `delay` seconds after it takes a connection."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        super().__init__()

    def _loop(self, conn) -> None:
        time.sleep(self.delay)
        super()._loop(conn)


class Alive:
    """A Child stand-in for the boot patience."""

    def __init__(self, alive: bool = True) -> None:
        self.alive = lambda: alive


class ConnectionTableTests(unittest.TestCase):
    def test_the_hosts_table_lists_a_connected_client_until_it_closes(self) -> None:
        with socket.socket() as srv:
            srv.bind((HOST, 0))
            srv.listen(2)
            port = srv.getsockname()[1]
            client = socket.create_connection((HOST, port))  # queued, never accepted
            mine = client.getsockname()[1]
            self.assertIn(mine, loopback_peers(port))
            client.close()
            time.sleep(0.2)
            self.assertNotIn(mine, loopback_peers(port) or [])


class QmpSilenceTests(unittest.TestCase):
    def test_a_late_greeting_on_a_rejoin_is_waited_for_and_said(self) -> None:
        stub, said = LateQmp(3.5), []  # past the 3 s that used to be read as "busy"
        patience = qmp.Patience(stub.port, 2.0, lambda line, kind: said.append(line))
        client = qmp.QmpClient.connect(HOST, stub.port, patience=patience)
        self.assertEqual(client.execute("query-status"), {"running": True})
        client.close()
        self.assertTrue(any("slow to answer" in line for line in said), said)

    def test_a_late_greeting_on_boot_is_waited_for_and_said(self) -> None:
        stub, said = LateQmp(1.5), []
        with mock.patch.object(qemu, "SAY_FIRST", 0.5):
            boot = qemu.Boot(stub.port, Alive(), "tcg", lambda line, kind: said.append(line), 10)
            qmp.QmpClient.connect(HOST, stub.port, patience=boot).close()
        self.assertTrue(any("still starting" in line and "tcg" in line for line in said), said)

    def test_a_channel_held_by_another_client_is_busy_at_once(self) -> None:
        stub = FakeQmp()
        holder = qmp.QmpClient.connect(HOST, stub.port)
        started = time.monotonic()
        with self.assertRaises(qmp.QmpBusy) as held:
            qmp.QmpClient.connect(HOST, stub.port)
        self.assertLess(time.monotonic() - started, 2.0)  # not a fixed wait
        self.assertIn("another client", str(held.exception))
        with self.assertRaises(ViwoError) as busy:
            QemuSession({"qmp": stub.port, "gdb": 1, "pid": 0})._q()
        self.assertEqual(busy.exception.code, "busy")
        holder.close()
        again = qmp.QmpClient.connect(HOST, stub.port)  # free again once the holder left
        again.close()

    def test_silence_past_the_limit_with_nobody_else_is_slow_not_busy(self) -> None:
        stub = LateQmp(3.0)
        with self.assertRaises(qmp.QmpSlow) as slow:
            qmp.QmpClient.connect(HOST, stub.port, patience=qmp.Patience(stub.port, limit=0.75))
        self.assertIn("no other client holds it", str(slow.exception))

    def test_without_the_table_a_silence_says_both_possibilities(self) -> None:
        stub = LateQmp(2.0)
        with mock.patch.object(qmp, "loopback_peers", return_value=None):
            with mock.patch.object(qmp, "SHORT", 0.5):
                with self.assertRaises(qmp.QmpBusy) as either:
                    qmp.QmpClient.connect(HOST, stub.port)
        self.assertIn("cannot be read", str(either.exception))

    def test_boot_gives_up_when_qemu_exits_or_at_its_deadline(self) -> None:
        stub = LateQmp(3.0)
        with self.assertRaises(qmp.QmpError) as gone:
            qmp.QmpClient.connect(HOST, stub.port, patience=qemu.Boot(stub.port, Alive(False),
                                  "tcg", print, 10))  # fmt: skip
        self.assertIn("exited while starting", str(gone.exception))
        with self.assertRaises(qmp.QmpSlow):
            boot = qemu.Boot(stub.port, Alive(), "tcg", print, 0.5)
            qmp.QmpClient.connect(HOST, stub.port, patience=boot)


class GdbHeldTests(unittest.TestCase):
    def test_a_stub_held_by_another_client_is_busy_and_said(self) -> None:
        stub = FakeGdbStub()
        holder = GdbClient.connect(HOST, stub.port)
        started = time.monotonic()
        with self.assertRaises(GdbBusy):
            GdbClient.connect(HOST, stub.port)
        self.assertLess(time.monotonic() - started, 2.0)
        session = QemuSession({"qmp": FakeQmp().port, "gdb": stub.port, "pid": 0})
        self.assertEqual(session.read_mem(0, 4), b"")
        self.assertIn("another client", session.wall().detail)
        session.release()
        holder.close()


class StartLeavesNothingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.image = self.root / "disk.img"
        self.image.write_bytes(b"\0" * 512)

    def _rt(self, mode: str, delay: float):
        folder = self.root / "qemu"
        folder.mkdir(parents=True, exist_ok=True)
        script = folder / "qemu-system-x86_64.py"
        script.write_text(FAKE_QEMU.format(python=sys.executable, mode=mode, delay=delay))
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        tool = script
        if sys.platform == "win32":
            tool = folder / "qemu-system-x86_64.cmd"
            tool.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        (self.root / "rt").mkdir(exist_ok=True)
        return runtime(self.root / "rt", f"[plugins]\ngeneric = on\n[tools]\nqemu = {tool}\n")

    def _start(self, rt):
        ctx = core_context(rt, "isolate", self.root, self.root / "work")
        ctx.staging = self.root / "vm"
        target = PatchTarget(exe=self.root / "G.exe", workspace=self.root / "ws", image=self.image)
        return rt.backends["qemu"].start(target, ctx)

    def _assert_no_qemu_left(self) -> None:
        pid = int((self.root / "qemu" / "pid.txt").read_text())
        end = time.monotonic() + 10
        while pid_alive(pid) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertFalse(pid_alive(pid), "the stand-in QEMU is still running")

    def test_a_qemu_slow_to_greet_still_starts(self) -> None:
        session = self._start(self._rt("serve", 3.5))  # the old client gave up at 3 s
        self.assertIsInstance(session, QemuSession)
        session.close()
        self._assert_no_qemu_left()

    def test_a_qemu_that_exits_during_boot_is_said(self) -> None:
        failed = self._start(self._rt("exit", 1.0))
        self.assertEqual(failed.kind, OutcomeKind.FAILED)
        self.assertIn("exited while starting", failed.error)
        self._assert_no_qemu_left()

    def _running(self, then):
        """`_up` once the stand-in runs (a loaded host may take seconds to start it), then
        `then`, so a short boot deadline or a fault is never earlier than the process."""
        pid = self.root / "qemu" / "pid.txt"

        def up(*args):
            end = time.monotonic() + 60
            while not pid.is_file() and time.monotonic() < end:
                time.sleep(0.05)
            time.sleep(0.2)  # its pid is written whole
            return then(*args)

        return up

    def test_a_qemu_past_its_boot_deadline_is_stopped(self) -> None:
        rt = self._rt("serve", 20)
        with mock.patch.object(qemu, "BOOT_WAIT", 1.0):
            with mock.patch.object(qemu, "_up", side_effect=self._running(qemu._up)):
                failed = self._start(rt)
        self.assertIn("did not answer within", failed.error)
        self._assert_no_qemu_left()

    def test_a_fault_after_the_launch_stops_the_qemu(self) -> None:
        rt = self._rt("serve", 20)

        def fault(*_args):
            raise RuntimeError("fault while waiting")

        with mock.patch.object(qemu, "_up", side_effect=self._running(fault)):
            with self.assertRaises(RuntimeError):
                self._start(rt)
        self._assert_no_qemu_left()

    def test_a_record_that_cannot_be_written_stops_the_guest_and_leaves_none(self) -> None:
        rt, ws = self._rt("serve", 0), self.root / "ws"
        req = sessions.IsolateRequest(ws, self.image, tier="qemu", guest={"headless": True})
        with mock.patch.object(sessions.guest, "drop", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                sessions.start(rt, req)
        self._assert_no_qemu_left()
        record = sessions.folder(ws) / "session.json"
        self.assertFalse(record.exists() or record.with_name("session.json.part").exists())


if __name__ == "__main__":
    unittest.main()
