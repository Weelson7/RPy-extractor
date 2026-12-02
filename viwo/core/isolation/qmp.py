"""A tiny QMP client (QEMU Machine Protocol: JSON lines over a socket) for snapshots and a guest
memory dump (doc 11.8 T2). Stdlib socket + json; QEMU's own control channel, not code of ViWo's
reaching into the guest.

QEMU serves one QMP client at a time and queues a second one unanswered, and a QEMU that is still
starting, or starved on a loaded host, does not answer either; so a silence alone does not say
which. Until QEMU's first two answers (the greeting, then capabilities) the client reads in short
slices and asks a Patience after each one what the silence means: the host's own TCP table says
whether another client is connected (`loopback_peers`); a QEMU this call has just launched is
waited for until its boot deadline (qemu.Boot)."""

import json
import socket
import time

from viwo.os import loopback_peers


class QmpError(Exception):
    """A QMP `error` reply or a connection fault."""


class QmpBusy(QmpError):
    """Another client holds QEMU's control channel."""


class QmpSlow(QmpError):
    """QEMU took the connection but has not answered in the time given; nobody else holds it."""


SLICE = 0.25  # seconds between two looks while QEMU is silent
SHORT = 3.0  # without the host's connection table: how long a silence is waited for
GREETING = 30.0  # a rejoin: how long QEMU may stay silent while nobody else holds the channel
LATE = 3.0  # a silence this long is said
REPLY = 600.0  # a dump of a large guest takes a while


def others(port: int, sock: socket.socket | None = None) -> bool | None:
    """Whether a client other than `sock` is connected to the port (None: the table is unread)."""
    peers, mine = loopback_peers(port), sock.getsockname()[1] if sock is not None else 0
    return None if peers is None else any(p != mine for p in peers)


def held(port: int) -> str:
    return f"another client holds QEMU's control channel (port {port})"


class Patience:
    """A rejoin: QEMU runs (its session was started earlier) and anybody may hold the channel."""

    def __init__(self, port: int, dial: float = 10.0, say=None, limit: float = GREETING) -> None:
        self.port, self.dial, self.say, self.limit = port, dial, say, limit
        self.since = time.monotonic()
        self._quiet = 0.0  # when QEMU's silence began
        self._said = False

    def waited(self) -> float:
        return time.monotonic() - self.since

    def refused(self, exc: OSError) -> None:
        """The port does not take the connection: retry, or raise to give up. A port that refuses
        while a client is connected has its one-place queue full: busy, at once."""
        if others(self.port):
            raise QmpBusy(held(self.port)) from exc
        if self.waited() >= self.dial:
            raise exc

    def silent(self, sock: socket.socket) -> None:
        """Connected, no answer yet: return to keep waiting, or raise what the silence means."""
        now = time.monotonic()
        self._quiet = self._quiet or now
        quiet, someone = now - self._quiet, others(self.port, sock)
        if someone:
            raise QmpBusy(held(self.port))
        if someone is None and quiet >= SHORT:
            raise QmpBusy(
                f"QEMU took the connection but said nothing in {SHORT:g} s: another client holds "
                "its control channel, or it is slow (this host's connection table cannot be read "
                "to tell which)"
            )
        if quiet >= self.limit:
            raise QmpSlow(
                f"QEMU took the connection but said nothing in {self.limit:g} s and no other "
                "client holds it: it is still starting or the host is loaded"
            )
        if quiet >= LATE and not self._said and self.say is not None:
            self._said = True
            self.say(
                "QEMU is slow to answer on its control channel (nobody else holds it); "
                f"waiting up to {self.limit:g} s",
                "info",
            )


class QmpClient:
    def __init__(self, sock: socket.socket, patience: Patience) -> None:
        self._sock = sock
        self._buf = bytearray()
        self._greeting = self._read_json(patience)  # the server's QMP greeting
        self.execute("qmp_capabilities", patience=patience)  # leave negotiation mode

    @classmethod
    def connect(
        cls, host: str, port: int, deadline: float = 10.0, patience: Patience | None = None
    ) -> "QmpClient":
        patience = patience or Patience(port, deadline)
        while True:
            try:
                sock = socket.create_connection((host, port), timeout=5.0)
                break
            except OSError as exc:
                patience.refused(exc)
                time.sleep(0.2)
        try:
            sock.settimeout(SLICE)
            client = cls(sock, patience)
            sock.settimeout(REPLY)
        except BaseException:
            sock.close()
            raise
        return client

    def _read_json(self, patience: Patience | None = None) -> dict:
        while b"\n" not in self._buf:
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout:
                if patience is None:
                    raise
                patience.silent(self._sock)
                continue
            if not chunk:
                raise QmpError("the QMP socket closed")
            self._buf.extend(chunk)
        line, _, rest = self._buf.partition(b"\n")
        self._buf = bytearray(rest)
        return json.loads(line.decode("utf-8"))

    def execute(self, command: str, patience: Patience | None = None, **arguments):
        """Run one command; skip asynchronous events until its return (or raise on error)."""
        msg = {"execute": command}
        if arguments:
            msg["arguments"] = arguments
        self._sock.sendall(json.dumps(msg).encode("utf-8") + b"\n")
        while True:
            reply = self._read_json(patience)
            if "error" in reply:
                raise QmpError(reply["error"].get("desc", command))
            if "return" in reply:
                return reply["return"]

    def monitor(self, line: str) -> str:
        """Run a human-monitor command (savevm/loadvm) and return its text output."""
        return self.execute("human-monitor-command", **{"command-line": line}) or ""

    def close(self) -> None:
        self._sock.close()
