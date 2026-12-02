"""Argument definitions of the core `viwo` subcommands (doc 12.4); `cli.py` wires them."""

import argparse
from pathlib import Path

from viwo.contracts.pipeline import (
    CarveMode,
    ExtractionMode,
    ExtractionRequest,
    MixedPolicy,
    OnExisting,
)
from viwo.core.capture.policy import CONFIRMATION, DEFAULT_AUTO

EPILOG = """examples:
  viwo survey D:/Games                 what can be pulled from each game (read-only)
  viwo extract D:/Games/Foo --workspace out/foo
  viwo unpack data.pak --out out/pak --slot unarchive.upak --backend spare
  viwo slots --check                   run every bound backend's self-test
  viwo install --all                   every missing pinned tool into third_party/
  viwo install --game skyrim-se        what an index entry needs (tools, scripts)
  viwo capture D:/Games/Foo --exe Foo.exe --workspace out/foo --confirm

global flags: --ini PATH, --os auto|linux|windows, --features a,b, --json (envelope on stdout),
--quiet (no progress lines on stderr), --verbose (also the effective ini and bindings);
before the command, for this run: --plugin ID=on|off, --slot SLOT=MAIN[,SPARE].
exit codes: 0 ok | 1 failed or not found | 2 bad request or config | 3 refused (folder
containment, unsupported OS layer) | 4 strict preflight failed | 130 cancelled (Ctrl+C).
Errors print "viwo: <code>: <message>" and a hint; `--json` prints the envelope instead."""


def core_commands(command) -> None:
    """info, slots, detect, extract, replay, unpack, then the tool commands."""
    command("info", "OS layer, plugins, slot bindings, problems")
    command("slots", "slot bindings and dependency status").add_argument(
        "--check", action="store_true", help="run every bound backend's self-test (exit 1 on fail)"
    )
    command("detect", "which engine a game folder uses (read-only)").add_argument(
        "game", type=Path, help="the game folder"
    )
    extract_args(command("extract", "extract a game folder into a workspace"))
    rp = command("replay", "re-run the extraction stored in a run record")
    rp.add_argument("record", type=Path, help="<workspace>/.extraction_metadata/runs/<id>.json")
    rp.add_argument("--workspace", type=Path, required=True, help="folder to extract into")
    rp.add_argument("--on-existing", choices=["new", "replace", "cancel"], default="ask")
    rp.add_argument("--option", action="append", default=[], help="secret: plugin.key=value")
    up = command("unpack", "unpack one archive (nested archives too)")
    up.add_argument("archive", type=Path, help="one archive file (zip, rpa, pck, pak, ...)")
    up.add_argument("--out", type=Path, required=True, help="empty output folder")
    up.add_argument("--option", action="append", default=[], help="plugin.key=value")
    up.add_argument("--slot", help="force one slot, e.g. unarchive.7z (no nested unpack)")
    up.add_argument("--backend", help="main | spare | <backend id> for that slot")
    tool_commands(command)


def runtime_commands(command) -> None:
    """viwo dump / viwo trace (D3): a running game's memory, or its API calls through Frida;
    viwo hook / viwo profile (D4): the user's own Frida script in it, where its CPU time goes."""
    texts = {
        "dump": "write a memory dump of a running game (D3)",
        "trace": "trace a running game's API calls with Frida (D3)",
        "hook": "run your own Frida script in a running game (D4)",
        "profile": "sample where a running game spends its CPU time (D4)",
    }
    for name, text in texts.items():
        cmd = command(name, text)
        cmd.add_argument("--pid", type=int, default=0, help="the process id")
        cmd.add_argument("--name", default="", help="or its image name, e.g. ULTRAKILL.exe")
        cmd.add_argument("--workspace", type=Path, required=True, help="where .runtime/ lands")
        if name == "trace":
            cmd.add_argument("--functions", default="CreateFileW", help="frida-trace -i globs")
        if name == "hook":
            cmd.add_argument("--script", type=Path, required=True, help="your Frida script (.js)")
        if name != "dump":
            cmd.add_argument("--seconds", type=float, default=10, help="how long to run")


def agent_commands(command) -> None:
    """viwo agent / viwo record (D2): the engine's runtime agent in a copy, the game's sound;
    viwo attach (D3): x64dbg or Cheat Engine on the game itself."""
    ag = command("agent", "run the engine's runtime agent in a patched copy (UE4SS, BepInEx)")
    ag.add_argument("game", type=Path, help="the game folder (read-only; a copy runs)")
    ag.add_argument("--exe", type=Path, required=True, help="the game executable")
    ag.add_argument("--workspace", type=Path, required=True, help="where .runtime/agent/ lands")
    ag.add_argument("--copy", type=Path, help="the patched copy to use (default: beside it)")
    ag.add_argument("--timeout", type=float, default=600, help="seconds to wait for the agent")
    rc = command("record", "record the game's sound (system output) to WAV")
    rc.add_argument("--workspace", type=Path, required=True, help="where .runtime/audio/ lands")
    rc.add_argument("--seconds", type=float, default=10, help="how long to record")
    at = command("attach", "continue in x64dbg or Cheat Engine on the game itself (D3)")
    at.add_argument("game", type=Path, help="the game folder")
    at.add_argument("--target", metavar="KEY", help="target key from the listing (no key: list)")
    at.add_argument("--tool", default="", help="x64dbg-gui | cheatengine-gui (default: the first)")
    at.add_argument("--pid", type=int, default=0, help="x64dbg: attach to this process")
    at.add_argument("--workspace", type=Path, help="where .runtime/ lands (required to attach)")
    at.add_argument("--confirm", action="store_true", help=f"I confirm: {CONFIRMATION}")


def capture_command(command) -> None:
    """capture: unattended by default (--auto SECONDS: one frame, then the game stops; 0 = F12)."""
    cp = command("capture", "runtime GPU capture with RenderDoc (opt-in; see --help)")
    cp.description = (
        "Runs the game under RenderDoc: one frame after --auto seconds, then the game stops "
        "(--auto 0: take captures yourself with F12, quit when done); every capture is harvested "
        "into the workspace. Opt-in: add `capture` to [startup] features and pass --confirm once "
        "per game. Anti-cheat and online titles only produce warnings; you are responsible."
    )
    cp.add_argument("game", type=Path, help="the game folder")
    cp.add_argument("--exe", type=Path, required=True, help="the game executable to launch")
    cp.add_argument("--workspace", type=Path, required=True, help="where captures are gathered")
    cp.add_argument("--confirm", action="store_true", help=f"I confirm: {CONFIRMATION}")
    cp.add_argument("--auto", type=float, default=DEFAULT_AUTO, metavar="SECONDS", help=AUTO)


AUTO = "one frame after SECONDS, then the game stops (default 30; 0 = press F12 yourself)"
MODE_HELP = "mod (default): over the game's own files where the engine can; overwrite: rewritten"
RECIPE_HELP = (
    "default phase1-safe; phase3-audio and phase3-video are LOSSY: they run only when named"
)


def tool_commands(command) -> None:
    """survey, repack, capture, sanitize, config, install, diag, indexes, workbook."""
    cf = command("config", "generate the distro config files, or check config files strictly")
    cf.add_argument("action", choices=["generate", "check"], help="generate distros/ or check")
    cf.add_argument("paths", nargs="*", type=Path, help="check: files; generate: output folder")
    su = command("survey", "read-only coverage report for a game or a whole library")
    su.add_argument("folder", type=Path, help="one game folder, or a folder of games")
    su.add_argument("--deep", action="store_true", help="also run the carver on unknown blobs")
    rk = command("repack", "build a patched copy of the game with the files you edited")
    rk.add_argument("workspace", type=Path, help="the workspace holding your edited files")
    rk.add_argument("--out", type=Path, help="target folder for the patched copy")
    rk.add_argument("--plan", action="store_true", help="only show what would be written")
    rk.add_argument("--mode", choices=["mod", "overwrite"], default="mod", help=MODE_HELP)
    rk.add_argument("--option", action="append", default=[], help="plugin.key=value (secrets too)")
    capture_command(command)
    runtime_commands(command)
    agent_commands(command)
    analysis_command(command)
    diff_command(command)
    patch_command(command)
    mod_command(command)
    from viwo.core.sanitizer import RECIPES

    sz = command("sanitize", "find empty, junk, duplicate, mislabeled or broken files")
    sz.add_argument("workspace", type=Path, help="a ViWo workspace")
    sz.add_argument("--recipe", choices=[r["id"] for r in RECIPES], help=RECIPE_HELP)
    sz.add_argument("--apply", action="store_true", help="apply every action of the plan")
    sz.add_argument("--undo", metavar="TOKEN", help="undo an earlier --apply")
    ins = command("install", "install pinned tools into third_party/ (checksums verified)")
    ins.add_argument("ids", nargs="*", help="dependency ids (see `viwo slots`)")
    ins.add_argument("--all", action="store_true", help="everything missing that can be installed")
    ins.add_argument(
        "--game", metavar="SLUG", help="what an index entry needs (indexes/games/<slug>)"
    )
    ins.add_argument(
        "--game-version", default="any", help="index folder under the slug (default: any)"
    )
    dg = command("diag", "zip logs, run records and tool status for a bug report (no secrets)")
    dg.add_argument("--out", type=Path, help="zip path (default: in the logs folder)")
    ix = command("indexes", "per-game indexes: update to the latest release for this version")
    ix.add_argument("action", choices=["update"], help="update: fetch the latest indexes release")
    guide_commands(command)


def guide_commands(command) -> None:
    """viwo workbook / viwo runbook (doc 19): the guides for the child tools."""
    wb = command("workbook", "step-by-step how-tos for a child tool's own interface (doc 19.1)")
    wb.add_argument("id", nargs="?", default="", help="a workbook id (none: list them)")
    rb = command("runbook", "named step sequences: list, show or run one (doc 19.2)")
    rb.add_argument("id", nargs="?", default="", help="a runbook id (none: list them)")
    rb.add_argument("--run", action="store_true", help="run its steps (else: show them)")
    rb.add_argument("--workspace", type=Path, help="the workspace the steps run in (to run)")
    rb.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="game=...")
    rb.add_argument("--from", dest="start", type=int, default=1, help="the step to start at")


def patch_command(command) -> None:
    """viwo patch (T1): byte and AOB patches into a marked patched copy."""
    pt = command("patch", "apply a patch set (*.patch.json) to a patched copy of the game (T1)")
    pt.add_argument("game", type=Path, help="the game folder (read-only)")
    pt.add_argument("patchset", type=Path, help="the patch set file")
    pt.add_argument(
        "--out", type=Path, help="the patched copy (an existing one is patched in place)"
    )
    pt.add_argument("--plan", action="store_true", help="only check where each patch lands")


def mod_command(command) -> None:
    """viwo mod (T2): a patched copy's changes as a distributable zip, checked and applied."""
    md = command("mod", "package a patched copy as a mod, check it, or apply it to a copy (T2)")
    md.add_argument("action", choices=["pack", "check", "apply"], help="what to do with the mod")
    md.add_argument("game", type=Path, help="the game folder (read-only)")
    md.add_argument("mod", type=Path, nargs="+", help="the mod zip(s); apply takes several")
    md.add_argument("--copy", type=Path, help="pack: the patched copy; apply: the copy to write")
    md.add_argument("--name", default="", help="pack: the mod's name (default: the zip name)")
    md.add_argument("--requires", default="", help="pack: comma-separated mods it needs")
    md.add_argument("--after", default="", help="pack: comma-separated mods it loads after")


def diff_command(command) -> None:
    """viwo diff (A3): two Ghidra exports of one binary from two game versions."""
    df = command("diff", "compare two analyses of a binary, function by function (A3)")
    df.add_argument("old", type=Path, help=".analysis/ghidra-headless/<key> of the older version")
    df.add_argument("new", type=Path, help="the same folder for the newer version")
    df.add_argument(
        "--out",
        type=Path,
        help="where diff.json and diff.txt go (default: <new>/../../diff/<old>--<new>/)",
    )


def analysis_command(command) -> None:
    """viwo analyze (doc 6): list the targets, run one, or open it in the GUI tool."""
    an = command("analyze", "static analysis of a game binary (Ghidra headless; opt-in)")
    an.description = (
        "Lists the binaries the plugins propose (--list), runs the analyzer for one target into "
        "<workspace>/.analysis/, or opens the prepared project in the GUI tool (--open). Opt-in: "
        "add `analysis` to [startup] features; you are responsible for having the right to "
        "analyse the binaries."
    )
    an.add_argument("game", type=Path, help="the game folder (read-only; the binary is copied)")
    an.add_argument("--workspace", type=Path, help="where .analysis/ lands (required to run)")
    an.add_argument("--target", metavar="KEY", help="target key from --list")
    an.add_argument("--list", action="store_true", help="only list the targets")
    an.add_argument("--open", metavar="HANDOFF", nargs="?", const="", help="continue in Ghidra")
    an.add_argument("--timeout", type=int, default=0, help="seconds (default 4 h)")
    an.add_argument(
        "--slot", default="", help="another analyzer for the target (see --list extras)"
    )
    an.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="analyzer option, repeatable (analysis.emulate / .symbolic: start=, args=, dump=, "
        "find=, avoid=, max_insns=)",
    )


def extract_args(ex: argparse.ArgumentParser) -> None:
    ex.add_argument("game", type=Path, help="the game folder (opened read-only)")
    ex.add_argument("--workspace", type=Path, required=True, help="folder to extract into")
    ex.add_argument("--plugin", help="force one plugin")
    ex.add_argument("--mixed", help="comma-separated plugins for mixed mode")
    ex.add_argument(
        "--policy",
        choices=[p.value for p in MixedPolicy],
        default="selected",
        help="mixed mode: the plugins named, the ones whose detection fired, or all",
    )
    ex.add_argument("--exts", help="comma-separated extensions to keep, e.g. .png,.ogg")
    ex.add_argument(
        "--on-existing",
        choices=["new", "replace", "cancel"],
        default="ask",
        help="workspace already used: extract next to it, replace it, or stop (default: ask)",
    )
    ex.add_argument("--option", action="append", default=[], help="plugin.key=value")
    ex.add_argument(
        "--carve",
        choices=[c.value for c in CarveMode],
        default="unknown",
        help="find embedded files in blobs: unrecognized files (default), all files, or off",
    )


def options(items: list[str]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for item in items:
        owner_key, _, value = item.partition("=")
        owner, _, key = owner_key.partition(".")
        out.setdefault(owner, {})[key] = value
    return out


def request(args) -> ExtractionRequest:
    opts = options(args.option)
    mode, plugins = ExtractionMode.AUTO, ()
    if args.plugin:
        mode, plugins = ExtractionMode.SINGLE, (args.plugin,)
    elif args.mixed:
        mode, plugins = ExtractionMode.MIXED, tuple(p.strip() for p in args.mixed.split(","))
    exts = frozenset(e.strip().lower() for e in args.exts.split(",")) if args.exts else None
    return ExtractionRequest(
        str(args.game),
        str(args.workspace),
        exts,
        mode,
        plugins,
        MixedPolicy(args.policy),
        plugin_options=opts,
        on_existing=OnExisting(args.on_existing),
        carve=CarveMode(args.carve),
    )
