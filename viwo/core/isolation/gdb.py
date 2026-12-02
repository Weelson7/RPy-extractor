"""A tiny GDB Remote Serial Protocol client over a stdlib socket (doc 11.8 T2). ViWo speaks the
wire protocol to QEMU's own gdbstub (`-gdb tcp::PORT -S`) to read and write guest memory and to
stop and continue the target from outside the guest. It is a protocol client, not hypervisor,
driver or evasion code (CLAUDE.md), and it needs no gdb binary located on this host."""

import socket
import time

from viwo.os import loopback_peers

NUL = chr(0)  # VirtualBox ends a memory reply with one
ANSWER = 10.0  # seconds a stub may take to answer one packet


class GdbError(Exception):
    """A gdbstub error reply (`Enn`) or a framing fault."""


class GdbBusy(GdbError):
    """Another client (a debugger, another action) holds the stub, which serves one at a time."""


def _held(port: int, sock: socket.socket | None = None) -> None:
    """A stub serves one client and queues the next unanswered (or refuses it once its one-place
    queue is full): the host's TCP table says at once whether someone else is connected, instead
    of a silence read as a slow stub or a refusal read as a stub that is gone."""
    mine = sock.getsockname()[1] if sock is not None else 0
    if any(p != mine for p in loopback_peers(port) or []):
        raise GdbBusy(
            f"another client (a debugger, another action) holds the gdbstub (port {port})"
        )


def _checksum(data: str) -> str:
    return f"{sum(data.encode('latin-1')) & 0xFF:02x}"


def _decode(body: str) -> str:
    """Un-escape `}x` and expand `*` run-length encoding a stub may use in a reply."""
    out, i = [], 0
    while i < len(body):
        ch = body[i]
        if ch == "}" and i + 1 < len(body):
            out.append(chr(ord(body[i + 1]) ^ 0x20))
            i += 2
        elif ch == "*" and out and i + 1 < len(body):
            out.append(out[-1][-1] * (ord(body[i + 1]) - 29))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


class GdbClient:
    """One connection to a gdbstub. Memory ops need the target stopped (the caller suspends)."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buf = bytearray()

    @classmethod
    def connect(cls, host: str, port: int, deadline: float = 10.0) -> "GdbClient":
        """Open the connection, retrying while the stub's port is not up yet."""
        end = time.monotonic() + deadline
        while True:
            try:
                sock = socket.create_connection((host, port), timeout=5.0)
                break
            except OSError:
                if host == "127.0.0.1":
                    _held(port)  # refused while someone is connected: busy, at once
                if time.monotonic() >= end:
                    raise
                time.sleep(0.2)
        try:
            if host == "127.0.0.1":
                _held(port, sock)
            sock.settimeout(ANSWER)
            client = cls(sock)
            client._settle()
            return client
        except BaseException:
            sock.close()
            raise

    def _settle(self) -> None:
        """Take the stop reply some stubs (VirtualBox) send unasked when a client connects."""
        self._sock.settimeout(0.3)
        try:
            while self._read(1) == b"$":
                self._body()
        except (TimeoutError, OSError, GdbError):
            pass
        finally:
            self._buf.clear()
            self._sock.settimeout(ANSWER)

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout as exc:
                raise GdbError(f"the gdbstub did not answer within {ANSWER:g} s") from exc
            if not chunk:
                raise GdbError("the gdbstub closed the connection")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _recv_packet(self) -> str:
        while self._read(1) != b"$":
            pass
        return self._body()

    def _body(self) -> str:
        """The rest of a packet whose `$` was read: its payload, acknowledged."""
        body = bytearray()
        while (ch := self._read(1)) != b"#":
            body.extend(ch)
        self._read(2)  # the two checksum digits (trusted on a local socket)
        self._sock.sendall(b"+")
        return _decode(body.decode("latin-1"))

    def command(self, data: str) -> str:
        """Send one packet and return the reply's payload, re-sending on a NAK."""
        for _ in range(5):
            self._sock.sendall(b"$" + data.encode("latin-1") + b"#" + _checksum(data).encode())
            while (ack := self._read(1)) == b"$":  # a stop reply the stub sent unasked
                self._body()
            if ack == b"+":
                return self._recv_packet()
        raise GdbError(f"the gdbstub kept rejecting {data!r}")

    def read_mem(self, addr: int, size: int) -> bytes:
        reply = self.command(f"m{addr:x},{size:x}").rstrip(NUL)
        if not reply or reply.startswith("E"):
            raise GdbError(f"read {size} bytes at {addr:#x}: {reply or 'empty reply'}")
        return bytes.fromhex(reply)

    def write_mem(self, addr: int, data: bytes) -> None:
        reply = self.command(f"M{addr:x},{len(data):x}:{data.hex()}")
        if reply != "OK":
            raise GdbError(f"write at {addr:#x}: {reply or 'empty reply'}")

    def monitor(self, line: str) -> str:
        """One command of the stub's own console (`qRcmd`) and what it printed. A space is sent
        after the command: VirtualBox's stub drops a command's last character."""
        reply = self.command("qRcmd," + (line + " ").encode().hex())
        out = []
        while reply.startswith("O") and reply != "OK":
            out.append(bytes.fromhex(reply[1:]).decode("utf-8", "replace"))
            reply = self._recv_packet()
        if reply.startswith("E") or not reply:
            raise GdbError(f"monitor {line!r}: {reply or 'not supported'}")
        return "".join(out)

    def interrupt(self) -> str:
        """Stop a running target (raw Ctrl-C byte); returns the stop reply."""
        self._sock.sendall(b"\x03")
        return self._recv_packet()

    def cont(self) -> None:
        """Resume; the stop reply is left on the wire until the next interrupt."""
        self._sock.sendall(b"$c#" + _checksum("c").encode())
        self._read(1)  # the ack for the continue packet

    def drop(self) -> None:
        """Close without detaching: QEMU keeps the guest stopped (a detach would resume it)."""
        self._sock.close()

    def close(self) -> None:
        try:
            self._sock.sendall(b"$D#" + _checksum("D").encode())
        except OSError:
            pass
        finally:
            self._sock.close()
