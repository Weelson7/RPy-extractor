"""The Windows registry side of a change snapshot (doc 6.9): every value under the keys the user
names, read only. Elsewhere there is no registry: asking for a key there is said, not ignored."""

import sys

from viwo.contracts.errors import ViwoError

HIVES = {
    "HKCU": "HKEY_CURRENT_USER",
    "HKLM": "HKEY_LOCAL_MACHINE",
    "HKCR": "HKEY_CLASSES_ROOT",
    "HKU": "HKEY_USERS",
}
LIMIT = 50_000  # values per key tree: a whole hive is not a setting


def _open(path: str):
    import winreg

    hive, _, sub = path.replace("/", "\\").partition("\\")
    name = HIVES.get(hive.upper(), hive.upper())
    root = getattr(winreg, name, None)
    if root is None:
        raise ViwoError(
            "invalid_request", f"no registry hive {hive!r}", hint="HKCU, HKLM, HKCR, HKU"
        )
    try:
        return winreg.OpenKey(root, sub, 0, winreg.KEY_READ)
    except OSError as exc:
        raise ViwoError("not_found", f"registry key {path}: {exc.strerror or exc}") from exc


def _shown(data) -> str:
    """A value as text that compares and reads the same on both sides."""
    if isinstance(data, bytes):
        return data.hex(" ")
    if isinstance(data, list):
        return "\n".join(str(item) for item in data)
    return str(data)


def _walk(key, prefix: str, out: dict, notes: list) -> None:
    import winreg

    index = 0
    while len(out) < LIMIT:
        try:
            name, data, kind = winreg.EnumValue(key, index)
        except OSError:
            break
        out[f"{prefix}\\{name}" if prefix else name] = {"type": kind, "data": _shown(data)}
        index += 1
    index = 0
    while len(out) < LIMIT:
        try:
            child = winreg.EnumKey(key, index)
        except OSError:
            break
        index += 1
        try:
            with winreg.OpenKey(key, child, 0, winreg.KEY_READ) as sub:
                _walk(sub, f"{prefix}\\{child}" if prefix else child, out, notes)
        except OSError as exc:  # a subkey this user may not read: named, the rest still read
            notes.append(f"{prefix}\\{child}: not read ({exc.strerror or exc})")


def read(path: str) -> tuple[dict, list[str]]:
    """({value path under the key: {type, data}}, what could not be read) of one key tree."""
    if sys.platform != "win32":
        raise ViwoError("unavailable", "there is no registry on this system", hint="name folders")
    values, notes = {}, []
    with _open(path) as key:
        _walk(key, "", values, notes)
    if len(values) >= LIMIT:
        notes.append(f"{path}: more than {LIMIT:,} values, the rest not read (name a narrower key)")
    return values, notes


def difference(before: dict, after: dict) -> list[dict]:
    """Values added, removed or changed between two reads of one key tree."""
    rows = []
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        what = "added" if old is None else "removed" if new is None else "changed"
        rows.append({"value": name, "what": what, "old": (old or {}).get("data", ""),
                     "new": (new or {}).get("data", "")})  # fmt: skip
    return rows
