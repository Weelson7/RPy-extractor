"""Who is connected to a loopback port, from the host's own TCP table (doc 11.8): a client that
connected but is not answered can then tell "another client holds the server's one channel" from
"the server is slow". The server side of every connection, accepted or still queued, is listed as
established; one its client closed is not. Stdlib only: iphlpapi on Windows, /proc/net/tcp on
Linux; None where the table cannot be read."""

import ctypes
import struct
import sys

LOOPBACK = 0x0100007F  # 127.0.0.1 as both tables store it (network order, read little-endian)
TOO_SMALL = 122  # ERROR_INSUFFICIENT_BUFFER


def loopback_peers(port: int) -> list[int] | None:
    """The client-side ports of every established connection to 127.0.0.1:`port` (the clients
    connected to it), or None when this host's table cannot be read."""
    try:
        rows = _windows() if sys.platform == "win32" else _linux()
    except (OSError, ValueError, AttributeError, IndexError):
        return None
    return [remote for local, addr, remote, up in rows if local == port and addr == LOOPBACK and up]


def _swap(word: int) -> int:
    """A port stored in network order in the low 16 bits of a little-endian DWORD."""
    return ((word & 0xFF) << 8) | ((word >> 8) & 0xFF)


def _windows() -> list[tuple[int, int, int, bool]]:
    iphlpapi = ctypes.WinDLL("iphlpapi")
    size = ctypes.c_ulong(0)
    iphlpapi.GetTcpTable(None, ctypes.byref(size), False)
    for _ in range(4):  # the table can grow between the two calls
        buf = ctypes.create_string_buffer(size.value + 1024)
        size = ctypes.c_ulong(len(buf))
        code = iphlpapi.GetTcpTable(buf, ctypes.byref(size), False)
        if code == 0:
            break
        if code != TOO_SMALL:
            raise OSError(code, "GetTcpTable failed")
    else:
        raise OSError(TOO_SMALL, "GetTcpTable kept growing")
    count = struct.unpack_from("<I", buf, 0)[0]
    rows = []
    for i in range(count):  # MIB_TCPROW: state, local addr, local port, remote addr, remote port
        state, addr, lport, _, rport = struct.unpack_from("<5I", buf, 4 + 20 * i)
        rows.append((_swap(lport), addr, _swap(rport), state == 5))  # 5: ESTABLISHED
    return rows


def _linux() -> list[tuple[int, int, int, bool]]:
    rows = []
    with open("/proc/net/tcp", encoding="ascii") as table:
        next(table)  # the header
        for line in table:
            cols = line.split()
            addr, lport = cols[1].split(":")
            rport = cols[2].split(":")[1]
            rows.append((int(lport, 16), int(addr, 16), int(rport, 16), cols[3] == "01"))
    return rows
