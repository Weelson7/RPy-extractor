"""HTTP for downloads and update checks (doc 10): urllib with the system's proxy settings,
decided without the reverse name lookup Python makes on Windows before every request. With a
proxy and an exception list set in the system, `urllib.request.proxy_bypass` asks
`socket.getfqdn(host)`; where the network leaves that question unanswered it is 15 seconds of
silence, per request, before a byte leaves. A fully qualified name gains nothing from it, so it
is matched against the exception list as it is and by its address; a short name (one without a
dot), proxies named in the environment and every other OS keep Python's own answer."""

import base64
import re
import socket
import sys
import threading
import urllib.request
from urllib.parse import unquote, urlsplit

SETTINGS = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
_once = threading.Lock()
_state = {"ready": False}


def ready() -> None:
    """`urllib.request.urlopen` follows these rules from here on (set once per process)."""
    with _once:
        if not _state["ready"]:
            urllib.request.install_opener(urllib.request.build_opener(SystemProxy()))
            _state["ready"] = True


def exceptions() -> list[str]:
    """The system's proxy exception list (Windows: Internet Settings); [] when no proxy is on."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETTINGS) as key:
            if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
                return []
            listed = str(winreg.QueryValueEx(key, "ProxyOverride")[0])
    except OSError:
        return []
    return [test for test in listed.split(";") if test]


def listed(name: str, tests: list[str]) -> bool:
    """Whether a fully qualified host, or its address, is on the exception list (`*`, `?`)."""
    names = [name]
    try:
        address = socket.gethostbyname(name)
        names += [address] if address != name else []
    except OSError:
        pass
    for test in tests:
        if test == "<local>":  # names without a dot: not this one
            continue
        pattern = test.replace(".", r"\.").replace("*", r".*").replace("?", r".")
        if any(re.match(pattern, one, re.I) for one in names):
            return True
    return False


def direct(host: str) -> bool:
    """Whether the system's settings send `host` past the proxy."""
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    quick = sys.platform != "win32" or urllib.request.getproxies_environment()
    if quick or "." not in name:
        return bool(urllib.request.proxy_bypass(host))
    return listed(name, exceptions())


class SystemProxy(urllib.request.ProxyHandler):
    """The system's proxies (as urllib reads them), with `direct` deciding who goes past."""

    def proxy_open(self, req, proxy, type):  # noqa: A002 (urllib's own signature)
        if req.host and direct(req.host):
            return None
        asked = req.type
        parts = urlsplit(proxy if "://" in proxy else f"{type}://{proxy}")
        if parts.username and parts.password:
            pair = f"{unquote(parts.username)}:{unquote(parts.password)}".encode()
            req.add_header("Proxy-authorization", "Basic " + base64.b64encode(pair).decode())
        via = parts.scheme or type
        req.set_proxy(unquote(parts.netloc.rpartition("@")[2]), via)
        if asked in (via, "https"):
            return None  # the http(s) handler sends it (https: through a tunnel)
        return self.parent.open(req, timeout=req.timeout)
