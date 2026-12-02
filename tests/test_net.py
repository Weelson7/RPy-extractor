"""HTTP through the system's proxy settings (core/net.py, doc 10): who goes past the proxy is
decided without Python's reverse name lookup for fully qualified hosts, and with Python's own
answer everywhere else. No request leaves in these tests."""

from __future__ import annotations

import sys
import unittest
import urllib.request
from unittest import mock

from viwo.core import net


class _Parent:
    def __init__(self) -> None:
        self.opened = []

    def open(self, req, timeout=None):
        self.opened.append((req, timeout))
        return "opened"


class DirectTests(unittest.TestCase):
    def test_the_exception_list_matches_the_name_and_its_address(self) -> None:
        with mock.patch.object(net.socket, "gethostbyname", return_value="10.1.2.3"):
            self.assertTrue(net.listed("tools.example.org", ["*.example.org"]))
            self.assertTrue(net.listed("tools.example.org", ["nope", "10.1.*"]))
            self.assertTrue(net.listed("TOOLS.example.org", ["tools.example.or?"]))
            self.assertFalse(net.listed("tools.example.org", ["<local>", "example.com"]))
            self.assertFalse(net.listed("tools.example.org", []))
        with mock.patch.object(net.socket, "gethostbyname", side_effect=OSError("no dns")):
            self.assertTrue(net.listed("a.example.org", ["a.example.org"]))  # by name alone
            self.assertFalse(net.listed("a.example.org", ["10.*"]))

    def test_a_full_name_on_windows_is_never_looked_up_backwards(self) -> None:
        asked = mock.Mock(side_effect=AssertionError("the reverse lookup"))
        with (
            mock.patch.object(net.sys, "platform", "win32"),
            mock.patch.object(urllib.request, "getproxies_environment", return_value={}),
            mock.patch.object(net, "exceptions", return_value=["*.example.org"]),
            mock.patch.object(net.socket, "gethostbyname", return_value="10.1.2.3"),
            mock.patch.object(net.socket, "getfqdn", asked),
            mock.patch.object(urllib.request, "proxy_bypass", asked),
        ):
            self.assertTrue(net.direct("tools.example.org:443"))
            self.assertFalse(net.direct("api.github.com"))

    def test_python_keeps_its_own_answer_everywhere_else(self) -> None:
        stdlib = mock.Mock(return_value=1)
        with mock.patch.object(urllib.request, "proxy_bypass", stdlib):
            with mock.patch.object(net.sys, "platform", "linux"):
                self.assertTrue(net.direct("api.github.com"))
            with (
                mock.patch.object(net.sys, "platform", "win32"),
                mock.patch.object(urllib.request, "getproxies_environment", return_value={}),
            ):
                self.assertTrue(net.direct("intranet"))  # a short name: Python's lookup stays
            with (
                mock.patch.object(net.sys, "platform", "win32"),
                mock.patch.object(
                    urllib.request, "getproxies_environment", return_value={"https": "p:1"}
                ),
            ):
                self.assertTrue(net.direct("api.github.com"))  # proxies from the environment
        self.assertEqual(stdlib.call_count, 3)

    @unittest.skipUnless(sys.platform == "win32", "the Windows proxy settings")
    def test_the_systems_exception_list_is_read(self) -> None:
        import winreg

        values = {"ProxyEnable": (1, 4), "ProxyOverride": ("*.local;10.*;;<local>", 1)}
        key = mock.MagicMock()
        with (
            mock.patch.object(winreg, "OpenKey", return_value=key),
            mock.patch.object(winreg, "QueryValueEx", side_effect=lambda _k, name: values[name]),
        ):
            self.assertEqual(net.exceptions(), ["*.local", "10.*", "<local>"])
            values["ProxyEnable"] = (0, 4)
            self.assertEqual(net.exceptions(), [])
        with mock.patch.object(winreg, "OpenKey", side_effect=OSError("no key")):
            self.assertEqual(net.exceptions(), [])
        self.assertIsInstance(net.exceptions(), list)  # the real settings, whatever they are


class ProxyTests(unittest.TestCase):
    def handler(self) -> tuple[net.SystemProxy, _Parent]:
        handler, parent = net.SystemProxy({"https": "http://proxy.example:3128"}), _Parent()
        handler.parent = parent
        return handler, parent

    def test_a_direct_host_is_left_alone_and_another_goes_through_the_proxy(self) -> None:
        handler, _ = self.handler()
        req = urllib.request.Request("https://tools.example.org/a.zip")
        with mock.patch.object(net, "direct", return_value=True):
            self.assertIsNone(handler.proxy_open(req, "http://proxy.example:3128", "https"))
        self.assertEqual(req.host, "tools.example.org")
        with mock.patch.object(net, "direct", return_value=False):
            self.assertIsNone(handler.proxy_open(req, "http://proxy.example:3128", "https"))
        self.assertEqual((req.host, req._tunnel_host), ("proxy.example:3128", "tools.example.org"))
        self.assertFalse(req.has_header("Proxy-authorization"))

    def test_a_proxy_with_a_name_and_password_and_one_of_another_kind(self) -> None:
        handler, parent = self.handler()
        req = urllib.request.Request("http://tools.example.org/a.zip")
        with mock.patch.object(net, "direct", return_value=False):
            self.assertIsNone(handler.proxy_open(req, "me:p%40ss@proxy.example:8080", "http"))
            self.assertEqual(req.host, "proxy.example:8080")
            self.assertEqual(req.get_header("Proxy-authorization"), "Basic bWU6cEBzcw==")
            ftp = urllib.request.Request("ftp://files.example.org/a.zip", headers={})
            ftp.timeout = 7
            self.assertEqual(handler.proxy_open(ftp, "http://proxy.example:3128", "ftp"), "opened")
        self.assertEqual(parent.opened, [(ftp, 7)])

    def test_urlopen_follows_these_rules_once(self) -> None:
        system = {"https": "http://proxy.example:3128"}  # whatever this machine has set
        with (
            mock.patch.dict(net._state, {"ready": False}),
            mock.patch.object(urllib.request, "getproxies", return_value=system),
            mock.patch.object(urllib.request, "install_opener") as install,
        ):
            net.ready()
            net.ready()
        (opener,) = install.call_args.args
        proxies = [h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual([type(h) for h in proxies], [net.SystemProxy])  # Python's own is out
        self.assertEqual(install.call_count, 1)


if __name__ == "__main__":
    unittest.main()
