"""OS layer selection (doc 1). Absolute imports keep the stdlib `os` module intact."""

import sys
from typing import Mapping, Sequence

from viwo.contracts.errors import ViwoError
from viwo.contracts.os import OS

from ._started import pid_started  # noqa: F401  (the workspace lock's owner identity)
from ._tcp import loopback_peers  # noqa: F401  (who holds a loopback control channel)
from .linux import LinuxOS
from .windows import WindowsOS

OS_LAYERS = {"linux": LinuxOS, "windows": WindowsOS}


def pid_alive(pid: int) -> bool:
    """Whether a process id still runs on this host (the workspace lock's owner check)."""
    return WindowsOS.pid_alive(pid) if host_os_id() == "windows" else LinuxOS.pid_alive(pid)


def host_os_id() -> str:
    return "windows" if sys.platform == "win32" else "linux"


def select_os(
    os_id: str = "auto", tool_overrides: Mapping[str, str | Sequence[str]] | None = None
) -> OS:
    key = host_os_id() if os_id in ("", "auto") else os_id
    if key not in OS_LAYERS:
        raise ViwoError("invalid_request", f"unknown OS layer: {os_id}")
    layer = OS_LAYERS[key](tool_overrides)
    if not layer.is_supported_host():
        raise ViwoError("refused", f"OS layer '{key}' cannot run on this host")
    return layer
