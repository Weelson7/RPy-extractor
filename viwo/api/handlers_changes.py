"""CHANGES (doc 6.9): "change it in the app, then show me what changed", on the active workspace.
POST {action: snap, name, folders[], registry[], keepMb?} records the places; {action: diff,
name} says what is different now; {action: list} names the snapshots. Reads only those places;
the snapshot is written under the workspace's `.changes/`."""

from pathlib import Path

from viwo.contracts.errors import ViwoError

from .app import App, failure, safe


def _listed(d: dict, key: str) -> list[str]:
    given = d.get(key) or []
    items = given.split(",") if isinstance(given, str) else list(given)
    return [str(item).strip() for item in items if str(item).strip()]


def what_changed(app: App, d: dict) -> dict:
    from viwo.core import changes

    action, name = str(d.get("action") or "list"), str(d.get("name") or "").strip()
    if action == "list":
        return safe(lambda: {"success": True, "snapshots": changes.names(app.workspace)})
    if action == "diff":
        return safe(lambda: {"success": True, **changes.diff(app.workspace, name)})
    if action != "snap":
        return failure(ViwoError("invalid_request", f"no action {action!r}", hint="snap|diff|list"))
    folders = [Path(f) for f in _listed(d, "folders")]
    if any(not f.is_absolute() for f in folders):
        return failure(ViwoError("invalid_request", "folders must be absolute paths"))
    try:
        keep = int(d.get("keepMb") or changes.KEEP_MB)
    except (TypeError, ValueError):
        return failure(ViwoError("invalid_request", "keepMb must be a whole number"))
    keys = _listed(d, "registry")
    return safe(
        lambda: {"success": True, **changes.snap(app.workspace, name, folders, keys, None, keep)}
    )
