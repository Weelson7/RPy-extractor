"""The patching arm's commands (doc 16.2b T1-T2): `viwo patch` and `viwo mod`."""

from pathlib import Path

from viwo.cli_lock import held
from viwo.contracts.errors import Envelope, ViwoError


def patch_command(command) -> None:
    """viwo patch (T1): byte and AOB patches into a marked patched copy."""
    pt = command("patch", "apply a patch set (*.patch.json) to a patched copy of the game (T1)")
    pt.add_argument("game", type=Path, help="the game folder (read-only)")
    pt.add_argument("patchset", type=Path, nargs="?", help="the patch set file")
    pt.add_argument(
        "--out", type=Path, help="the patched copy (an existing one is patched in place)"
    )
    pt.add_argument("--plan", action="store_true", help="only check where each patch lands")
    pt.add_argument("--status", action="store_true", help="did the game change since --out?")
    pt.add_argument(
        "--update", action="store_true", help="find the copy's patches in the updated game again"
    )


def patch(rt, args, printer) -> Envelope:
    from viwo.core import patchsets

    if not args.game.is_dir():
        raise ViwoError("not_found", f"game folder not found: {args.game}")
    if args.status or args.update:
        return Envelope.success(_after_update(rt, args, printer))
    if args.patchset is None:
        raise ViwoError("invalid_request", "give the patch set file (or --status / --update)")
    if args.plan:
        return Envelope.success(patchsets.plan(args.game, patchsets.load(args.patchset), rt.os))
    if args.out is None:
        raise ViwoError("invalid_request", "give --out <folder> (or --plan)")
    with held(args.out, args.game, "patched copy"):  # two runs into one copy cannot interleave
        return Envelope.success(patchsets.apply(rt, args.game, args.patchset, args.out, printer))


def _after_update(rt, args, printer) -> dict:
    """--status: whether the game changed since the copy's sets were applied; --update: each
    patch found again by its pattern (--plan: only said), the copy rebuilt and patched."""
    from viwo.core import patch_update

    if args.out is None or not args.out.is_dir():
        raise ViwoError("invalid_request", "give --out <the patched copy>")
    if args.status:
        return patch_update.status(args.game, args.out)
    if args.plan:
        return patch_update.plan_update(rt, args.game, args.out)
    with held(args.out, args.game, "patched copy"):
        return patch_update.update(rt, args.game, args.out, printer)


def mod(rt, args, printer) -> Envelope:
    from viwo.core import mods

    if args.action == "check":
        return Envelope.success({"mods": [mods.check(args.game, m) for m in args.mod]})
    if args.copy is None:
        raise ViwoError("invalid_request", f"mod {args.action} needs --copy <patched copy>")
    if args.action == "pack":
        split = lambda text: [s.strip() for s in text.split(",") if s.strip()]  # noqa: E731
        needs = {"requires": split(args.requires), "after": split(args.after)}
        with held(args.copy, writes=False):  # packed while no other run changes the copy
            return Envelope.success(mods.pack(args.game, args.copy, args.mod[0], args.name, needs))
    with held(args.copy, args.game, "patched copy"):
        return Envelope.success(mods.apply(rt, args.game, args.mod, args.copy, printer))
