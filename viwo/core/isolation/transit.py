"""Deliberate take-downs of a session's guest (doc 11.8). A rollback on some tiers powers the guest
off and starts it again (VirtualBox restores a snapshot only with the VM off; Xen's `xl` destroys
the domain and restores it). Whoever watches the session from another process (the `viwo isolate
start` that holds it, any action that rejoins it) would take that gap for a guest that ended.
So the process that takes the guest down marks it in the session's folder for as long as it
runs (`transit/<pid>-<id>.json`: the action, its process, since when), whatever process that is
(a second CLI, the server, a patch that rolls back on its own); a mark whose process has died is
no longer one. Files of the session are removed through `drop`, which two processes may run on
the same file at once."""

import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from viwo.os import pid_alive

TRIES = 20  # x 0.1 s: how long a file in the middle of another process's deletion is waited for


def _marks(where: Path) -> Path:
    return where / "transit"


def drop(path: Path) -> bool:
    """Remove `path`; True once it is gone. Windows refuses a file another process is deleting
    at that moment (WinError 5, the file still listed): that is waited for, not raised."""
    for _ in range(TRIES):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if not path.exists():
                return True
            time.sleep(0.1)
    return not path.exists()


@contextmanager
def down(where: Path, action: str):
    """The guest is taken down and brought back by this process while the block runs."""
    mark = _marks(where) / f"{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
    mark.parent.mkdir(parents=True, exist_ok=True)
    body = {"action": action, "pid": os.getpid(), "since": time.time()}
    mark.write_text(json.dumps(body), encoding="utf-8")
    try:
        yield
    finally:
        drop(mark)
        try:
            mark.parent.rmdir()  # only when no other take-down is under way
        except OSError:
            pass


def active(where: Path) -> list[dict]:
    """The take-downs under way (their process still runs); a mark left by a process that died
    is removed."""
    found = []
    for mark in sorted(_marks(where).glob("*.json")) if _marks(where).is_dir() else ():
        try:
            body = json.loads(mark.read_text(encoding="utf-8"))
            pid = int(body["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue  # being written or removed right now: looked at again on the next call
        if pid == os.getpid() or pid_alive(pid):
            found.append(body)
        else:
            drop(mark)
    return found


def underway(where: Path) -> str:
    """'' when no take-down is under way, else what it is (for a message)."""
    marks = active(where)
    return ", ".join(sorted({str(m.get("action") or "?") for m in marks}))
