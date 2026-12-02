"""REFERENCES (doc 6.10): from words to the instruction. POST /api/refs {target, file?, text | at,
value?, to?, window?}: in one executable (`target`, or `file` inside the folder `target`), the
code that refers to the strings holding `text` (or to the file offset `at`) and the constants
beside it, as patch set entries. Only reads; the report is saved in the active workspace's
`.search/` (or said not to be, with the reason)."""

from viwo.cli_refs import number
from viwo.contracts.errors import ViwoError

from .app import App, failure, path_param, safe


def references(app: App, d: dict) -> dict:
    from viwo.core import refs
    from viwo.core.refs_code import Ask
    from viwo.core.search import results_folder

    target = path_param(d, "target")
    file = target / str(d.get("file") or "") if target is not None and target.is_dir() else target
    if file is None or not file.is_file():
        given = str(d.get("target") or "").strip() or "(none given)"
        return failure(ViwoError("not_found", f"no file at {given}", hint="one exe, dll or so"))
    try:
        at = number(d.get("at"), "at")
        what = {"at": at} if at is not None else {"text": str(d.get("text") or "")}
        ask = Ask(number(d.get("value"), "value"), number(d.get("to"), "to"))
        ask = Ask(ask.value, ask.to, number(d.get("window"), "window") or ask.window)
    except ViwoError as exc:
        return failure(exc)
    try:
        folder, unsaved = results_folder(file, app.workspace), []
    except ViwoError as exc:  # the answer still comes: only its report is not kept
        folder, unsaved = None, [f"the results are not saved in {app.workspace}: {exc.message}"]

    def run() -> dict:
        report = refs.find(file, what, ask, None, folder)
        return {"success": True, **report, "warnings": unsaved + report["warnings"]}

    return safe(run)
