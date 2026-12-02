"""REPORT (doc 6.8): the active workspace's report: what its newest extraction found, what can
go back into the game, what is one way and why, what can be patched, what stopped. POST writes
the text into the workspace's `.reports/` and answers the data, the text and where it is."""

from .app import App


def workspace_report(app: App, d: dict) -> dict:
    """POST /api/report {}: build the report of the active workspace and save its text."""
    from viwo.core import report
    from viwo.core.report_text import text

    def run() -> dict:
        data = report.write(app.rt, app.workspace)
        return {"success": True, **data, "text": text(data)}

    return app.locked(run)  # the file goes into the workspace: busy while a job writes there
