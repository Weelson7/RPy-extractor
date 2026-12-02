"""A workspace's report (doc 6.8): one readable summary of what the newest extraction found and
what can be done with it. What came out (by type, by tool, with every warning the run gave), what
can go back into the game and how (a loose file, a member its container's packer rewrites, a
decoded view its encoder writes back) against what is one way and why, what can be read as code
or patched (the analysis targets and their tools), and what stopped (a missing key, a missing
tool, a failed archive). It only reads: the run record, the provenance map, the bindings. The
text lands in the workspace under `.reports/`."""

import json
import time
from collections import Counter
from pathlib import Path

from viwo import __version__
from viwo.contracts import workspace as ws
from viwo.contracts.errors import ViwoError

from .provenance import entries
from .roundtrip_encode import _encoder, _Index, origin_parts
from .roundtrip_plan import _slot_of
from .workspace import read_json, write_atomic

REPORTS = ".reports"
BACK = ("member", "loose", "exported")


def newest_run(workspace: Path) -> dict:
    """The newest extraction's run record (the report's subject)."""
    runs = []
    for path in (workspace / ws.RUNS_DIR).glob("*.json"):
        data = read_json(path, {})  # an unreadable record is no run
        if isinstance(data.get("request"), dict) and data["request"].get("game_path"):
            runs.append((str(data.get("finished", "")), path.name, data))
    if not runs:
        raise ViwoError("not_found", "no extraction run record: extract into this workspace first")
    return max(runs, key=lambda run: run[:2])[2]


class Ways:
    """Whether each workspace file can go back into the game, and how or why not."""

    def __init__(self, rt, workspace: Path, game: Path) -> None:
        self.rt, self.game, self.index, self.packers = rt, game, _Index(workspace), {}
        self.there = game.is_dir()

    def _packer(self, container: str, owner: str) -> tuple[bool, str]:
        key = (container, owner)
        if key not in self.packers:
            try:
                slot, why, _ = _slot_of(self.rt, self.game, container, owner)
            except OSError:
                slot, why = "", "the game folder is not there to check its container"
            binding = self.rt.bindings.get(slot) if slot else None
            if not slot:
                self.packers[key] = (False, why or "no packer for this container")
            elif binding is None or not binding.bound:
                self.packers[key] = (False, f"{slot} has no tool here (see `viwo slots`)")
            else:
                self.packers[key] = (True, slot)
        return self.packers[key]

    def of(self, entry: dict) -> tuple[bool, str]:
        if not self.there:
            return False, "the game folder is not there: a patched copy is made from it"
        origin, kind = str(entry.get("origin", "")), entry.get("kind", "derived")
        if origin.startswith("decode:"):
            return self._decoded(origin)
        if kind == "loose":
            return True, "a loose game file, replaced in the patched copy"
        if kind in ("member", "exported"):
            ok, how = self._packer(entry.get("container", ""), entry.get("plugin", ""))
            return ok, f"written back into its container by {how}" if ok else how
        return False, f"{kind} file: writing it back is not supported"

    def _decoded(self, origin: str) -> tuple[bool, str]:
        backend, source, out = origin_parts(origin)
        slot, every = self.index.sources(self.rt, backend, source, out)
        encoder, one_way = _encoder(self.rt, slot, backend) if slot else (None, "nothing reads it")
        if encoder is None:
            return False, f"a decoded view, one way: {one_way}"
        found = [e for e in every if e.get("kind") in BACK]
        if not found:
            return False, "a decoded view whose source is no longer in the workspace"
        ok, how = self.of(found[0])
        if not ok:
            return False, f"a decoded view whose source cannot go back ({how})"
        return True, f"encoded back by {slot}, its source then {how}"


def _editable(rt, workspace: Path, game: Path) -> dict:
    """Per file type: how many files go back and how many are one way, with the reasons."""
    ways, groups = Ways(rt, workspace, game), {}
    for entry in entries(workspace):
        ok, how = ways.of(entry)
        group = groups.setdefault(entry["path"].split("/", 1)[0], {"back": 0, "oneWay": 0})
        group["back" if ok else "oneWay"] += 1
        group.setdefault("how" if ok else "why", Counter())[how] += 1
    for group in groups.values():
        for key in ("how", "why"):
            group[key] = dict(group.get(key, Counter()).most_common())
    return dict(sorted(groups.items()))


def _targets(rt, game: Path) -> list[dict]:
    """What can be read as code or patched: every analysis target with the tool bound for it."""
    from .analysis import slot_for, targets_for

    out = []
    for target in targets_for(rt, game) if game.is_dir() else []:
        binding = rt.bindings.get(slot_for(target.kind))
        tool = binding.main if binding is not None and binding.bound else ""
        files = [path.name for path in target.paths[:3]]
        out.append({"key": target.key, "kind": target.kind, "files": files, "tool": tool})
    return out


def _walls(rt, result: dict) -> list[str]:
    """What stopped: every warning of the run, each plugin's error, each slot with no tool."""
    walls = list(result.get("checks", {}).get("warnings", []))
    for run in result.get("plugins", []):
        if run.get("error"):
            walls.append(f"plugin {run['id']}: {run['error']}")
        plugin = rt.plugins.get(run["id"])
        for slot in plugin.slot_definitions() if plugin is not None else ():
            binding = rt.bindings.get(slot.slot_id)
            if binding is not None and not binding.bound:
                why = binding.reasons[0] if binding.reasons else "its tool is missing"
                walls.append(f"{slot.slot_id} has no tool: {why}")
    return list(dict.fromkeys(walls))


def build(rt, workspace: Path) -> dict:
    """The report as data (the CLI's --json, the API)."""
    record = newest_run(workspace)
    result, game = record.get("result", {}), Path(record["request"]["game_path"])
    plugins = [
        {"id": p["id"], "confidence": p.get("detection", {}).get("confidence", 0)}
        for p in result.get("plugins", [])
    ]
    return {
        "workspace": str(workspace),
        "game": str(game),
        "gameThere": game.is_dir(),
        "finished": record.get("finished", ""),
        "viwo": {"run": record.get("viwo", ""), "now": __version__},
        "plugins": plugins,
        "found": {
            "archives": [result.get("archivesExtracted", 0), result.get("archivesFound", 0)],
            "files": result.get("copiedFiles", 0),
            "byType": result.get("copiedByExt", {}),
            "byTool": result.get("byBackend", {}),
        },
        "editable": _editable(rt, workspace, game),
        "targets": _targets(rt, game),
        "walls": _walls(rt, result),
    }


def write(rt, workspace: Path) -> dict:
    """Build the report and write its text into the workspace; the data plus where it is."""
    from .report_text import text

    report = build(rt, workspace)
    out = workspace / REPORTS / f"report-{time.strftime('%Y%m%d-%H%M%S')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(out, text(report))
    write_atomic(out.with_suffix(".json"), json.dumps(report, indent=2))
    return {**report, "report": str(out)}
