"""`viwo changes` (dynamic arm, doc 6.9): "change it in the app, then show me what changed".
`snap NAME` records the folders and registry keys you name; change one setting in the running
app; `diff NAME` says which file, which bytes and which registry value are different now. It
only reads those places; the snapshot lives in the workspace's `.changes/`."""

from pathlib import Path

from viwo.contracts.errors import Envelope, ViwoError


def changes_command(command) -> None:
    ch = command("changes", "snapshot folders and registry keys, then show what an app changed")
    what = "snap: record the places; diff: what differs now; list: the snapshots"
    ch.add_argument("action", choices=("snap", "diff", "list"), help=what)
    ch.add_argument("name", nargs="?", default="", help="the snapshot's name")
    ch.add_argument("--workspace", type=Path, required=True, help="where .changes/ lands")
    ch.add_argument("--folder", type=Path, action="append", default=[], help="a folder to watch")
    ch.add_argument(
        "--registry", action="append", default=[], help=r"a key to watch: HKCU\Software\Vendor\App"
    )
    ch.add_argument("--keep-mb", type=int, default=8, help="copy files up to this size (byte diff)")


def changes(rt, args, printer) -> Envelope:
    from viwo.core import changes as core

    if args.action == "list":
        return Envelope.success({"snapshots": core.names(args.workspace)})
    if not args.name:
        raise ViwoError("invalid_request", f"changes {args.action} needs the snapshot's name")
    if args.action == "snap":
        done = core.snap(
            args.workspace, args.name, args.folder, args.registry, printer, args.keep_mb
        )
    else:
        done = core.diff(args.workspace, args.name, printer)
    return Envelope.success(done, list(done.get("warnings", ())))


def text(data: dict) -> str:
    """A diff as lines a person reads: each file with its changed ranges, each registry value."""
    if "snapshots" in data:
        rows = [f"{s['name']:<20} {s['taken']}  {', '.join(s['where'])}" for s in data["snapshots"]]
        return "\n".join(rows) or "no snapshot in this workspace"
    if "snapshot" in data:
        counts = f"{data['files']:,} file(s), {data['values']:,} registry value(s)"
        return f"Snapshot {data['name']}: {counts}\nSaved: {data['snapshot']}"
    lines = []
    for row in data["files"]:
        size = f"  ({row['size'][0]:,} -> {row['size'][1]:,} bytes)" if "size" in row else ""
        lines.append(f"{row['what']:<8} {row['folder']}\\{row['file']}{size}")
        lines += [f"    {mark}" for mark in row.get("lines", [])]  # a text file: its lines
        for r in row.get("ranges", []) if not row.get("lines") else ():
            lines.append(f"    @{r['offset']:#x}: {r['original']} -> {r['patched']}")
        lines += [f"    {row['why']}"] if row.get("why") else []
    for row in data["values"]:
        lines.append(
            f"{row['what']:<8} {row['key']}\\{row['value']}: {row['old']!r} -> {row['new']!r}"
        )
    total = f"{len(data['files'])} file(s), {len(data['values'])} registry value(s) differ"
    return "\n".join([*lines, f"{total} since {data['taken']}", f"Saved: {data['saved']}"])
