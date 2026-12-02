"""The workspace report as text a person reads (Markdown, doc 6.8): `core.report.build`'s data
in five short sections. Counts first, then the reasons, each said once with how many files it
covers."""

SHOWN = 12  # reasons, targets and walls listed before "and N more"
STOPPED = "## What the run said, and what stopped"


def _more(lines: list[str], total: int) -> list[str]:
    return lines if total <= SHOWN else [*lines, f"- ... and {total - SHOWN:,} more"]


def _found(report: dict) -> list[str]:
    found = report["found"]
    done, seen = found["archives"]
    types = ", ".join(f"{ext} {n:,}" for ext, n in sorted(found["byType"].items()))
    tools = ", ".join(f"{tool} x{n}" for tool, n in sorted(found["byTool"].items()))
    lines = [
        "## What came out",
        f"- {found['files']:,} file(s) in the workspace; {done} of {seen} archive(s) unpacked.",
    ]
    lines += [f"- By type: {types}."] if types else []
    return lines + ([f"- Unpacked by: {tools}."] if tools else [])


def _editable(report: dict) -> list[str]:
    groups = report["editable"]
    back = sum(g["back"] for g in groups.values())
    one_way = sum(g["oneWay"] for g in groups.values())
    lines = [
        "## What you can change",
        f"- {back:,} file(s) can go back into the game (edit them, then PATCHED COPY or "
        f"`viwo repack`); {one_way:,} are one way.",
    ]
    for name, group in groups.items():
        lines.append(f"- `{name}/`: {group['back']:,} back, {group['oneWay']:,} one way")
        lines += [f"  - back, {n:,}: {how}" for how, n in group["how"].items()]
        lines += [f"  - one way, {n:,}: {why}" for why, n in group["why"].items()]
    return lines


def _targets(report: dict) -> list[str]:
    lines = ["## What can be read as code or patched"]
    if not report["gameThere"]:
        return [*lines, "- The game folder is not there any more, so nothing was looked for."]
    if not report["targets"]:
        return [*lines, "- No plugin proposes a target in this game (see ANALYSIS for any file)."]
    shown = [
        f"- `{t['key']}` ({t['kind']}): {', '.join(t['files'])}; "
        + (f"tool {t['tool']}" if t["tool"] else "no tool bound here (`viwo slots`)")
        for t in report["targets"][:SHOWN]
    ]
    hint = (
        "- A byte patch: `viwo search` gives each hit as a patch set entry; `viwo patch` applies."
    )
    return [*lines, *_more(shown, len(report["targets"])), hint]


def _walls(report: dict) -> list[str]:
    walls = report["walls"]
    if not walls:
        return [STOPPED, "- Nothing: the run gave no warning and every tool was there."]
    return [STOPPED, *_more([f"- {wall}" for wall in walls[:SHOWN]], len(walls))]


def text(report: dict) -> str:
    plugins = ", ".join(f"{p['id']} ({p['confidence']:.0%})" for p in report["plugins"]) or "none"
    version = report["viwo"]
    head = [
        "# ViWo report",
        f"- Game: `{report['game']}`" + ("" if report["gameThere"] else " (not there any more)"),
        f"- Workspace: `{report['workspace']}`",
        f"- Extracted: {report['finished'] or 'time not recorded'}, by ViWo {version['run']}"
        + ("" if version["run"] == version["now"] else f" (this is {version['now']})"),
        f"- Engine plugin(s): {plugins}",
    ]
    parts = [head, _found(report), _editable(report), _targets(report), _walls(report)]
    return "\n\n".join("\n".join(part) for part in parts) + "\n"
