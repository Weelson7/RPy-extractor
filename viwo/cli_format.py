"""Human-readable CLI output (`--json` keeps the machine envelope)."""

import json
import textwrap
from typing import Any

from .cli_search import text as search_text


def _bar(value: float, width: int = 20) -> str:
    filled = round(max(0.0, min(1.0, value)) * width)
    return "#" * filled + "." * (width - filled)


def detect(data: dict) -> str:
    rows = sorted(data.items(), key=lambda kv: -kv[1]["confidence"])
    lines = ["ENGINE      CONFIDENCE                  EVIDENCE"]
    for plugin, d in rows:
        evidence = ", ".join(d["evidence"]) or "-"
        lines.append(f"{plugin:<11} {_bar(d['confidence'])} {d['confidence']:.2f}  {evidence}")
    return "\n".join(lines)


def _where(d: dict) -> str:
    """third_party / python / PATH or ini, from the dependency report."""
    if not d["available"]:
        return "pinned: viwo install " + d["id"] if d.get("installable") else "manual"
    if "third_party" in d["location"].replace("\\", "/").split("/"):
        return "third_party"
    return "python" if d["kind"] == "python" else "PATH or ini"


def slots(data: dict) -> str:
    lines = ["SLOT                     MAIN                 SPARE"]
    for slot_id, b in sorted(data.get("slots", data.get("bindings", {})).items()):
        main = b["main"] or "-- unbound --"
        flag = " (promoted)" if b.get("promoted") else ""
        spare = "- (main only)" if b.get("policy") == "main_only" else b.get("spare") or "-"
        spare += " (supplements)" if b.get("policy") == "supplement" and b.get("spare") else ""
        lines.append(f"{slot_id:<24} {main + flag:<20} {spare}")
    deps = data.get("dependencies")
    if deps:
        lines += [
            "",
            f"{'DEPENDENCY':<16} {'STATUS':<8} {'VERSION':<14} {'WHERE':<24} LOCATION / HOW",
        ]
        for d in deps:
            state = "found" if d["available"] else "missing"
            version = str(d.get("version") or "-")[:14]
            lines.append(
                f"{d['id']:<16} {state:<8} {version:<14} {_where(d):<24} "
                f"{d['location'] or d['hint']}"
            )
        lines.append("")
        lines.append("missing tools: `viwo install --all` (pinned, checksums verified) or SYSTEM")
    return "\n".join(lines)


def slots_check(data: dict) -> str:
    """`viwo slots --check`: one line per bound backend self-test."""
    lines = [f"{'SLOT':<24} {'BACKEND':<22} {'ROLE':<6} RESULT"]
    for c in data.get("checks", []):
        state = "ok" if c["ok"] else f"FAIL: {c['reason']}"
        lines.append(f"{c['slot']:<24} {c['backend']:<22} {c['role']:<6} {state}")
    checked, failed = len(data.get("checks", [])), len(data.get("failed", []))
    lines += ["", f"{checked} backend(s) checked, {failed} failed"]
    return "\n".join(lines)


def info(data: dict) -> str:
    head = [
        f"ViWo     : {data.get('version', '')}",
        f"OS layer : {data['os']}",
        f"Startup  : {data['ini']}",
        f"Plugins  : {', '.join(data['plugins'])}",
        "",
    ]
    tail = ["", "Notes:", *[f"  - {p}" for p in data["problems"]]] if data["problems"] else []
    return "\n".join(head) + "\n" + slots(data) + "\n".join(tail)


def extraction(data: dict) -> str:
    plugins = ", ".join(p["id"] for p in data.get("plugins", [])) or data["extractorType"]
    lines = [
        f"Extracted with: {plugins} ({data.get('mode', 'auto')})",
        f"Archives      : {data['archivesExtracted']}/{data['archivesFound']} unpacked",
        f"Files         : {data['copiedFiles']} collected from {data['scannedFiles']} scanned",
    ]
    groups = ", ".join(f"{k} {v}" for k, v in data["copiedByExt"].items())
    if data.get("carvedFiles"):
        lines.append(
            f"Carved        : {data['carvedFiles']} embedded file(s) from unrecognized data"
        )
    lines.append(f"Groups        : {groups or '-'}")
    if data.get("byBackend"):
        lines.append(
            "Backends      : " + ", ".join(f"{k} x{v}" for k, v in data["byBackend"].items())
        )
    for warning in data["checks"]["warnings"]:
        lines.append(f"WARNING       : {warning}")
    lines.append(f"Run record    : {data.get('runRecord', '-')}")
    return "\n".join(lines)


def unpack(data: dict) -> str:
    backends = ", ".join(f"{k} x{v}" for k, v in data["byBackend"].items())
    lines = [
        f"Unpacked {data['archives']} archive(s), {data['files']} file(s) -> {data['out']}",
        f"Backends: {backends}",
    ]
    return "\n".join(lines + [f"FAILED  : {f}" for f in data["failures"]])


def _mb(size: int) -> str:
    return f"{size / 1e6:,.1f} MB"


def survey(data: dict) -> str:
    if not data["games"]:
        return "No games found: pick a game folder or a folder of game folders."
    lines = []
    for g in data["games"]:
        lines.append(f"\n{g['path']}")
        cover = f"{_bar(g['coverage'])} {g['coverage']:.0%}"
        lines.append(f"  engine   {g['engine']} ({g['confidence']:.2f})  coverage {cover}")
        for cat, c in g["categories"].items():
            lines.append(f"  {cat:<18} {c['files']:>7} files  {_mb(c['bytes']):>12}")
        for u in g["unknown"]:
            kind = "dense: encrypted/compressed" if u["dense"] else "structured: try --deep"
            lines.append(f"  ? {u['file']}  {_mb(u['bytes'])}  ({kind})")
        lines += [f"  missing: {m}" for m in g["missingTools"]]
    covered = sum(1 for g in data["games"] if g["coverage"] >= 0.99)
    return "\n".join(lines + [f"\n{covered}/{len(data['games'])} game(s) fully covered"])


def repack(data: dict) -> str:
    lines = [f"Game    : {data['game']}", f"Edits   : {data['edits']} file(s)"]
    lines += [f"Mode    : {data['mode']} (asked)"] if data.get("mode") else []
    for item in data["plan"]:
        where = item["container"] or "loose files"
        lines.append(f"Plan    : {where} -> {item['slot']} ({len(item['members'])} member(s))")
        lines += [f"          {item['mode'].upper()}: {item['why']}"] if item.get("mode") else []
        lines += [f"          - {d}: removed" for d in item.get("drops", [])]
        for way in item.get("ways", []):
            lines.append(f"          {way['file']} -> {way['member']} ({way['encoder']})")
    for r in data.get("results", []):
        state = "verified" if not r["failed"] else f"FAILED: {', '.join(r['failed'][:5])}"
        lines.append(f"Packed  : {r.get('output') or r['container'] or 'loose files'} {state}")
        lines += [f"          note: {note}" for note in r.get("notes", [])]  # never silent
    lines += [f"Skipped : {s}" for s in data["skipped"]] + [
        f"Warning : {w}" for w in data["warnings"]
    ]
    if "verified" in data:
        lines.append(
            f"Result  : {data['target']} ({'verified' if data['verified'] else 'NOT verified'})"
        )
    return "\n".join(lines)


def sanitize(data: dict) -> str:
    if "restored" in data:
        return f"Restored {data['restored']} file(s), removed {data.get('removed', 0)} made"
    lines = [f"{f['action']:<9} {f['path']}  ({f['message']})" for f in data["findings"]]
    lines.append(
        f"{len(data['findings'])} finding(s) in {data['scanned']} file(s), plan {data['planId']}"
        f" ({data['recipeId']})"
    )
    if "applied" in data:
        done = data["applied"]
        for item in done.get("converted", ()):  # what each file became (doc 5.1)
            lines.append(f"{item['action']:<9} {item['path']} -> {', '.join(item['made'])}")
        if done.get("skipped"):  # each one is a warning line too
            n = len(done["skipped"])
            lines.append(f"Not applied {n} action(s): a file they rest on changed since the scan")
        lines.append(f"Applied {done['applied']} action(s); undo with --undo {done['undoToken']}")
    return "\n".join(lines)


def _indent(text: str) -> str:
    return textwrap.fill(text, 96, initial_indent="   ", subsequent_indent="   ")


def workbook(data: dict) -> str:
    """The list (id, tool, steps, title), or one workbook's steps to follow in the tool."""
    if "workbook" not in data:
        books = data["workbooks"]  # the columns are as wide as their longest id and tool
        wide, tool = (max([w, *(len(b[k]) for b in books)]) for k, w in (("id", 28), ("tool", 12)))
        rows = [f"{'ID':<{wide}} {'TOOL':<{tool}} STEPS  TITLE"]
        for b in data["workbooks"]:
            head = f"{b['id']:<{wide}} {b['tool']:<{tool}} {len(b['steps']):>5}"
            rows.append(f"{head}  {b['title']}{' (yours)' if b['source'] == 'yours' else ''}")
        return "\n".join(rows)
    b = data["workbook"]
    lines = [f"{b['title']} ({b['tool']})", textwrap.fill(b["summary"], 99)]
    for number, step in enumerate(b["steps"], 1):
        lines += ["", f"{number}. {step['title']}", _indent(step["text"])]
        lines += [f"   keys: {', '.join(step['keys'])}"] if step["keys"] else []
        lines += [_indent(f"you should see: {step['expect']}")] if step["expect"] else []
    return "\n".join(lines)


def runbook(data: dict) -> str:
    """The list, one runbook's inputs and steps, or what a run did."""
    if "runbooks" in data:
        rows = [f"{'ID':<28} STEPS  TITLE"]
        for b in data["runbooks"]:
            mine = " (yours)" if b["source"] == "yours" else ""
            rows.append(f"{b['id']:<28} {len(b['steps']):>5}  {b['title']}{mine}")
        return "\n".join(rows)
    if "done" in data:  # what a run did (`runbook` is then the id)
        stop = f"; stopped at step {data['stoppedAt']}" if data["stoppedAt"] else ", every step"
        return f"Runbook {data['runbook']}: {len(data['done'])} action(s) run{stop}"
    b = data["runbook"]
    lines = [b["title"], textwrap.fill(b["summary"], 99), ""]
    lines += [f"input {i['name']}: {i['label']} (default {i['default']!r})" for i in b["inputs"]]
    for number, step in enumerate(b["steps"], 1):
        what = f"do {step['do']} {json.dumps(step['with'])}" if "do" in step else step["text"]
        lines += [f"{number}. {step['title']}", _indent(what)]
    return "\n".join(lines)


def generic(data: Any) -> str:
    """Plugin commands without a formatter: readable JSON."""
    return json.dumps(data, indent=2, default=str)


def error(err: dict) -> str:
    if err["code"] == "needs_decision" and (not err.get("hint") or "replace" in err["hint"]):
        flag = "re-run with --on-existing new | replace | cancel"
        err = {**err, "hint": f"{err['hint']}; {flag}" if err.get("hint") else flag}
    hint = f"\n  hint: {err['hint']}" if err.get("hint") else ""
    return f"viwo: {err['code']}: {err['message']}{hint}"


WELCOME = """ViWo // Vidya Wormhole - game reverse engineering, local only.

  viwo serve                         open the web UI in your browser
  viwo survey <games folder>         what ViWo can pull from each game (read-only)
  viwo extract <game> --workspace W  extract one game into a workspace
  viwo capture <game> --exe E --workspace W --confirm
                                     frames from the running game (RenderDoc, opt-in)
  viwo repack <workspace> --out P    patched copy of the game with your edits
  viwo slots                         which tools are installed, and where
  viwo install --all | --game SLUG   pinned tools into third_party/ (checksums verified)
  viwo indexes update                latest per-game indexes release for this version
  viwo config check startup.ini      strict configuration check
  viwo diag                          bundle logs and run records for a bug report

Three arms: `viwo static`, `viwo dynamic`, `viwo patching` (and `viwo system`) list their
commands; `viwo -h` lists them all with the exit codes, `viwo <command> -h` its options.

A community tool for everyone who wants to look inside a game. No boundaries in the code; a
disclaimer instead: ViWo and the tools it ships could be misused, nobody here condones or
suggests it, and the responsibility is yours (README: Philosophy, Legal and disclaimer)."""

FORMATTERS: dict[str, Any] = {
    "diag": lambda d: f"Diagnostics bundle written: {d['path']} (secrets stripped)",
    "indexes": lambda d: f"Indexes {d['tag']} installed into {d['where']}",
    "install": lambda d: "\n".join(
        [f"Installed: {', '.join(d['installed']) or 'nothing'}"]
        + ([f"Into     : {d['where']}"] if d.get("where") and d["installed"] else [])
        + [f"FAILED {k}: {v}" for k, v in d["failed"].items()]
        + (
            ["Try again: `viwo install <id>` (downloads resume from scratch)"]
            if d["failed"]
            else []
        )
    ),
    "detect": detect,
    "survey": survey,
    "repack": repack,
    "sanitize": sanitize,
    "config": lambda d: (
        f"Wrote {len(d['written'])} distro file(s) to {d['folder']}"
        if "written" in d
        else "OK: " + ", ".join(d["checked"])
    ),
    "capture": lambda d: "\n".join(
        [
            f"Captured {d['gathered']} file(s) with {d['backend']}; "
            f"{d['newVsStatic']} not found by static extraction",
            *(["warning: nothing was captured (see the log above)"] if not d["gathered"] else []),
            *(f"warning: {w}" for w in d.get("warnings", [])),
        ]
    ),
    "slots": slots,
    "info": info,
    "extract": extraction,
    "replay": extraction,
    "unpack": unpack,
    "workbook": workbook,
    "runbook": runbook,
    "search": search_text,
}
