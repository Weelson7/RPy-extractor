"""`viwo report` (static arm, doc 6.8): what a workspace's newest extraction found, what can go
back into the game and how, what is one way and why, what can be read as code or patched, and
what stopped. It only reads the run record, the provenance map and the bindings; the text is
saved in the workspace's `.reports/` unless --no-save."""

from pathlib import Path

from viwo.contracts.errors import Envelope, ViwoError


def report_command(command) -> None:
    rp = command("report", "what an extraction found, what can go back, what stopped")
    rp.add_argument("workspace", type=Path, help="a workspace ViWo extracted into")
    rp.add_argument("--no-save", action="store_true", help="print only; write nothing")


def report(rt, args) -> Envelope:
    from viwo.core import report as core

    from .cli_lock import held

    if not args.workspace.is_dir():
        raise ViwoError("not_found", f"workspace not found: {args.workspace}")
    if args.no_save:
        return Envelope.success(core.build(rt, args.workspace))
    core.newest_run(args.workspace)  # no record: said as that, before anything else
    with held(args.workspace):  # its file goes into the workspace
        return Envelope.success(core.write(rt, args.workspace))


def text(data: dict) -> str:
    from viwo.core.report_text import text as shown

    saved = f"\nSaved: {data['report']}" if data.get("report") else ""
    return shown(data).rstrip("\n") + saved
