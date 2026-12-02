"""Run-record context (doc 12.3): the effective ini, the slot bindings and each tool's version,
so that "same record + same tools" is checkable from the record alone. Cheap: no tool is run;
versions come from the pins (third_party/) or from the cached location."""

from viwo import __version__

from . import thirdparty
from .wiring.ini import looks_secret

SECRET = "<secret>"


def secret_keys(rt, owner: str, keys) -> set[str]:
    """Which of `keys` are secret (doc 2.1, 9.4): what the plugin declares `secret`, a key it
    does not declare whose name looks like one, and every key of an owner not loaded (off,
    misspelled): nothing says what it holds."""
    plugin = rt.plugins.get(owner)
    if plugin is None:
        return set(keys)
    kinds = {o.key: o.kind for o in plugin.manifest.options}
    return {k for k in keys if (kinds[k] == "secret" if k in kinds else looks_secret(k))}


def masked_options(rt, options) -> dict[str, dict[str, str]]:
    """Plugin options as a record or a report keeps them: secret values read `<secret>`."""
    out: dict[str, dict[str, str]] = {}
    for owner, values in options.items():
        hidden = secret_keys(rt, owner, values)
        out[owner] = {k: SECRET if k in hidden else str(v) for k, v in values.items()}
    return out


def record_context(rt) -> dict:
    """What a run record stores next to the request and the result."""
    home = thirdparty.home_of(rt.config)
    tools = {}
    for item in rt.dependency_report():
        if not item["available"]:
            continue
        version = thirdparty.installed_version(item["id"], home) or item.get("version", "") or ""
        tools[item["id"]] = {"version": version, "location": item["location"], "kind": item["kind"]}
    sources = getattr(rt.config, "sources", None)
    return {
        "viwo": __version__,
        "ini": str(rt.config.source),
        "ini_values": dict(sources) if isinstance(sources, dict) else {},
        "bindings": {
            sid: {"main": b.main, "spare": b.spare, "promoted": b.promoted}
            for sid, b in sorted(rt.bindings.items())
        },
        "tools": tools,
    }
