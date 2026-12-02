"""`viwo refs` (static arm, doc 6.10): from words to the instruction. In one executable, which
is only read: the strings that hold the words, the code that refers to each, and the constants
in the instructions around it, each as a patch set entry (doc 18.8)."""

from pathlib import Path

from viwo.contracts.errors import Envelope, ViwoError


def refs_command(command) -> None:
    rf = command("refs", "who refers to a string in an executable, and the constants beside it")
    rf.add_argument("file", type=Path, help="one executable (exe, dll, so); only read")
    what = rf.add_mutually_exclusive_group(required=True)
    what.add_argument("--text", help="words of a string in the file (any case; UTF-8, UTF-16LE)")
    what.add_argument("--at", help="a file offset instead (0x1a2b): a search hit, a global")
    rf.add_argument("--value", help="keep only the constants equal to this (20, 0x14)")
    rf.add_argument("--to", help="what the constant should become: fills in `patched`")
    rf.add_argument("--window", type=int, default=40, help="instructions read each side")
    rf.add_argument("--workspace", type=Path, help="where .search/ lands")


def number(given, name: str) -> int | None:
    try:
        return None if given in (None, "") else int(str(given).strip(), 0)
    except ValueError:
        why = f"{name} must be a whole number (20, -5, 0x14), not {given!r}"
        raise ViwoError("invalid_request", why) from None


def refs(rt, args, printer) -> Envelope:
    from viwo.core import refs as core
    from viwo.core.refs_code import Ask
    from viwo.core.search import results_folder

    what = {"text": args.text} if args.text is not None else {"at": number(args.at, "--at")}
    ask = Ask(number(args.value, "--value"), number(args.to, "--to"), args.window)
    if not args.file.is_file():
        raise ViwoError("not_found", f"no file at {args.file}", hint="one exe, dll or so")
    folder = results_folder(args.file, args.workspace)
    report = core.find(args.file, what, ask, printer, folder)
    unsaved = [] if folder else ["the results were not saved: give --workspace <folder>"]
    return Envelope.success(report, report["warnings"] + unsaved)


def text(d: dict) -> str:
    """Each string, the code that refers to it and the constants beside that, then the totals."""
    lines = []
    for target in d["targets"]:
        lines.append(f"{target['label']} @ {target['offset']:#x} va {target['va']:#x}")
        for ref in target["references"]:
            lines += _reference(ref)
    for lone in d["unreferenced"]:
        lines.append(f"{lone['label']} @ {lone['offset']:#x}: nothing refers to it by address")
    lines.append(
        f"{d['references']} reference(s), {d['constants']} constant(s) in {d['image']} "
        f"{Path(d['file']).name}"
    )
    return "\n".join(lines + ([f"Saved: {d['saved']}"] if d.get("saved") else []))


def _reference(ref: dict) -> list[str]:
    where = f"  {ref['kind']} {ref['section'] or '(no section)'} {ref['va'] or ref['offset']:#x}"
    via = f" (through the pointer @ {ref['via']:#x})" if "via" in ref else ""
    lines = [f"{where}: {ref.get('instruction') or ref.get('unread') or 'a stored address'}{via}"]
    for c in ref.get("constants", ()):
        fits = f"  ! {c['why']}" if c.get("fits") is False else ""
        lines.append(f"    {c['distance']:+4d}  {c['instruction']}  = {c['value']}{fits}")
        entry = ", ".join(f'"{k}": "{v}"' for k, v in c["patch"].items())
        lines.append(f"          patch {{{entry}}}")
        sig = c.get("signature") or {}
        if "pattern" in sig:
            lines.append(f"          sig {sig['pattern']} at {sig['at']}")
    if ref.get("moreConstants"):
        lines.append(f"    ... {ref['moreConstants']} more constant(s): give --value to pick")
    return lines
