"""Startup preflight (doc 9): check every dependency, then install the missing ones
automatically into third_party/ (pinned versions, checksums verified). Fully automated: no
manual step. Every check and install is an event, so the landing screen shows real progress.
"""

import importlib.metadata
import re
from concurrent.futures import ThreadPoolExecutor

from viwo.contracts.errors import ViwoError

from . import thirdparty
from .steps import tell, teller

NO_RUN = {"rdpython", "datatool"}  # a GUI host or a slow start: never run just for a version
ASKED_AT_ONCE = 8  # tools asked for their version side by side: each is a process to wait for


def _version_args(rt) -> dict[str, tuple[str, ...]]:
    """dep id -> how its backend pokes the tool (`Backend.self_check_args`, doc 8.6)."""
    return {
        spec.dep_id: backend.self_check_args
        for backend in rt.backends.values()
        for spec in backend.dependencies()
    }


def _version(rt, item: dict, how: dict) -> str:
    if not item["available"]:
        return ""
    if item["kind"] == "python":
        name = thirdparty.manifest()["python"].get(item["id"], item["id"]).split("==")[0]
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            return ""
    pinned = thirdparty.installed_version(item["id"], thirdparty.home_of(rt.config))
    if pinned or item["id"] in NO_RUN:
        return pinned
    args = how.get(item["id"], ("--version",))
    if not args:  # no version command (a GUI, a tool that only prints its usage): never run
        return ""
    try:
        result = rt.os.process.run([item["location"], *args], timeout=4)
    except OSError:  # not runnable on its own (a folder, a script): found, version unknown
        return ""
    text = (result.stdout or result.stderr or "").strip().splitlines()
    if not text:
        return ""
    number = re.search(r"\d+(?:\.\d+)+[\w.+-]*", text[0])  # "7-Zip 26.05 (x64) ..." -> 26.05
    return number.group(0) if number else text[0][:80]


def check(rt, say) -> list[dict]:
    """Every dependency with its version. A tool found outside third_party/ is run for its
    version: those runs go side by side (said in the list's order, each as it is known)."""
    items, how = rt.dependency_report(), _version_args(rt)
    with ThreadPoolExecutor(ASKED_AT_ONCE) as pool:
        versions = pool.map(lambda item: _version(rt, item, how), items)
        for index, (item, version) in enumerate(zip(items, versions), 1):
            item["version"] = version
            state = f"found {version}".strip() if item["available"] else "missing"
            tell(say, f"Checking {item['label']} ({index}/{len(items)}): {state}", "check")
    return items


def install(rt, dep_id: str, sink=None, cancel=None) -> dict:
    """Install one dependency into third_party/ (automated; nothing is asked of the user)."""
    say = teller(sink, "install")
    item = next((i for i in rt.dependency_report() if i["id"] == dep_id), None)
    if item is None or not thirdparty.installable(dep_id, item["kind"]):
        raise ViwoError("unavailable", f"{dep_id} has no automatic install on this platform")
    home = thirdparty.home_of(rt.config)
    tell(sink, f"Installing {item['label']} into {home / 'third_party'}", "install")
    if item["kind"] == "python":
        done = thirdparty.install_python(dep_id, home, rt.os.process)
    else:
        done = thirdparty.install_tool(dep_id, home, rt.os.process, say, cancel)
    tell(sink, f"Installed {item['label']}", "install")
    return {"installed": dep_id, "where": done}


FEATURE_FAMILIES = {"analysis": ("analysis",), "capture": ("capture", "runtime")}


def feature_tools(rt, feature: str) -> list[str]:
    """The missing, installable tools the main backends of a feature's slots need: what turning
    the feature on installs by itself (minimal prompts). Spares and handoffs stay on demand."""
    families = FEATURE_FAMILIES.get(feature, ())
    wanted = []
    for sid, slot in sorted(rt.slots.items()):
        backend = rt.backends.get(slot.default_main) if slot.family in families else None
        for spec in backend.dependencies() if backend is not None else ():
            if rt.os.tools.locate(spec) is None and thirdparty.installable(spec.dep_id, spec.kind):
                wanted.append(spec.dep_id)
    return list(dict.fromkeys(wanted))


def _install_missing(rt, todo: list[dict], sink, cancel) -> tuple[list[str], list[str]]:
    installed, failed = [], []
    for index, item in enumerate(todo, 1):
        tell(sink, f"Installing missing tools ({index}/{len(todo)}): {item['label']}", "install")
        try:
            install(rt, item["id"], sink, cancel)
            installed.append(item["id"])
        except ViwoError as exc:
            failed.append(f"{item['label']}: {exc.message}")
            tell(sink, f"Could not install {item['label']}: {exc.message}", "install", "warn")
    return installed, failed


def preflight(rt, sink=None, cancel=None) -> dict:
    """Checks, then (auto_install = on, the default) installs everything missing that can be."""
    tell(sink, f"Loaded {len(rt.plugins)} engine plugins, {len(rt.slots)} formats", "boot")
    items = check(rt, sink)
    home = thirdparty.home_of(rt.config)

    # a Python pin present at another version is installed again
    wanted = [
        i
        for i in items
        if not i["available"] or i["kind"] == "python" and thirdparty.python_stale(i["id"], home)
    ]
    missing = [i for i in wanted if i["installable"] and not i["onDemand"]]
    todo = missing if rt.config.auto_install else []
    installed, failed = _install_missing(rt, todo, sink, cancel)
    ready = sum(1 for i in items if i["available"]) + len(installed)
    tell(sink, f"Ready: {ready}/{len(items)} tools available", "ready")
    result = {"dependencies": items, "installed": installed, "failed": failed, "ready": ready}
    return {**result, "total": len(items), "problems": list(rt.problems)}


def strict_problems(rt) -> list[str]:
    """strict_preflight = on (doc 9.3 step 9): every enabled plugin's slots need a main backend."""
    problems = []
    for plugin_id, plugin in sorted(rt.plugins.items()):
        for slot in plugin.slot_definitions():
            binding = rt.bindings.get(slot.slot_id)
            if binding is not None and not binding.bound:
                problems.append(f"plugin {plugin_id}: {slot.slot_id} has no backend (tool missing)")
    return problems
