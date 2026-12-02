"""Server application state: runtime, jobs, active workspace, sort history, activity log."""

import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Mapping

from viwo.contracts.errors import ViwoError
from viwo.contracts.pipeline import (
    CarveMode,
    ExtractionMode,
    ExtractionRequest,
    MixedPolicy,
    OnExisting,
)
from viwo.core.hooks import Hooks
from viwo.core.jobs import JobRunner
from viwo.core.pipeline.guard import outside_games
from viwo.core.pipeline.runner import extract
from viwo.core.wiring.boot import Runtime, boot
from viwo.core.wiring.memory import guard
from viwo.core.workspace import foreign, precheck, workspace_lock


class App:
    def __init__(self, rt: Runtime, ini: Path | None = None) -> None:
        self.rt, self.ini = rt, ini
        self.server = server = rt.config.server
        self.jobs = JobRunner(hooks=Hooks.of(rt))  # [hooks] around every job (doc 9.5)
        self.workspace = server.workspace
        self.history: list[dict] = []
        self.recording: Any = None  # the workflow being recorded (api/recording.py, doc 19.3)
        self._log: deque[str] = deque(maxlen=2000)
        self._previews: set = set()  # the files open for a preview stream (server._preview)
        self._lock = threading.Lock()
        for folder in (server.logs, server.temp, server.workspace, server.merged):
            folder.mkdir(parents=True, exist_ok=True)  # a fresh install works out of the box
        self.log(f"[SERVER] {guard(rt)[0]}")  # never silent: the console says whether it holds

    def reload(self) -> None:
        """Boot again (after installing a tool) so new tools bind; jobs and workspace stay."""
        self.rt = boot(self.ini)
        self.jobs.hooks = Hooks.of(self.rt)

    def log(self, line: str) -> None:
        stamped = f"[{time.strftime('%H:%M:%S')}] {line}"
        with self._lock:
            self._log.append(stamped)
            path = self.server.logs / f"viwo-{time.strftime('%Y-%m-%d')}.log"
            try:
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(stamped + "\n")
            except OSError:
                pass  # logging must never break a request

    def preview(self, handle, opened: bool) -> None:
        with self._lock:
            (self._previews.add if opened else self._previews.discard)(handle)

    def release_previews(self) -> int:
        """Close every preview stream before the workspace is written: Windows refuses to move
        a file, or a folder holding one, that is open, and a page may hold a stream open for
        as long as it likes. The page asks again for what it still needs."""
        with self._lock:
            handles, self._previews = list(self._previews), set()
        for handle in handles:
            handle.close()
        return len(handles)

    def said(self, route: str, answer) -> None:
        """Never silent: every failure a route answers is a line in the log and the console,
        with its route, message and hint. A question (needs_decision) and a closed picker
        (cancelled) are not failures."""
        if not isinstance(answer, dict) or answer.get("success", answer.get("ok", True)):
            return
        err = answer.get("error")
        info = err if isinstance(err, dict) else {"message": err, **answer}
        if info.get("code") in ("needs_decision", "cancelled"):
            return
        hint = f" ({info['hint']})" if info.get("hint") else ""
        self.log(f"[FAILED] {route}: {info.get('message') or 'no message'}{hint}")

    def logs(self) -> list[str]:
        with self._lock:
            return list(self._log)

    def clear_logs(self) -> None:
        with self._lock:
            self._log.clear()

    def set_workspace(self, path: Path) -> None:
        with self._lock:
            if path != self.workspace:
                self.history.clear()  # undo history belongs to one workspace
            self.workspace = path

    def extract(self, payload: dict) -> dict:
        """One extraction as a job; returns the /api/extract response shape (doc 3.5)."""
        request = request_from_payload(payload, str(self.workspace))
        try:  # questions and refusals are answered before any job starts
            precheck(self.workspace, request.on_existing, self.server.workspace)
        except ViwoError as exc:
            return {**failure(exc), **DECISION, "needsDecision": exc.code == "needs_decision"}
        job = self.jobs.submit_with_listener(
            lambda e: self.log(e.legacy_line()),
            "extract",
            lambda jid, s, c: extract(self.rt, request, jid, s, c, self.server.workspace),
            background=False,
            where={"workspace": self.workspace, "game": request.game_path},
        )
        if job.error:
            asks = job.error["code"] == "needs_decision"
            return {**failure(job.error), **DECISION, "needsDecision": asks, "jobId": job.job_id}
        result = job.result.to_legacy_dict()
        self.set_workspace(Path(job.result.workspace))
        return {
            "success": True,
            "result": result,
            "assetPath": job.result.workspace,
            "extractorType": result["extractorType"],
            "detection": result["detection"],
            "jobId": job.job_id,
        }

    def job(self, kind: str, run: Callable[..., dict], where: dict | None = None) -> dict:
        """run(job_id, sink, cancel) in the foreground as a visible job; the v1 answer shape:
        the result plus jobId, or the failure dict. `where`: its workspace and game."""
        job = self.jobs.submit_with_listener(
            lambda e: self.log(e.legacy_line()), kind, run, background=False, where=where
        )
        if job.error:
            return {**failure(job.error), "jobId": job.job_id}
        return {**job.result, "jobId": job.job_id}

    def locked(
        self, fn: Callable[[], dict], folder: Path | None = None, writes: bool = True
    ) -> dict:
        """A call under the workspace lock: busy while a job writes there. One that writes
        into a foreign folder (a game folder, or the user's own, opened as the workspace) is
        refused: nothing there is trashed, deleted or renamed. A read-only call into a
        foreign folder runs without the lock, so nothing is written there. A call that writes
        into a game the guard knows (doc 3.1), a workspace made there included, is refused."""
        target = folder or self.workspace

        def held() -> dict:
            if writes:
                outside_games(target, "folder", reuse=True)  # a patched copy: patched in place
            if foreign(target):
                if writes:
                    raise ViwoError(
                        "refused",
                        f"{target} is not a ViWo workspace: nothing in it is moved or deleted",
                        hint="extract a game into it first, or open a workspace ViWo made",
                    )
                return fn()
            with workspace_lock(target):
                if writes:
                    self.release_previews()
                return fn()

        return self.answer(held, target)

    def answer(self, fn: Callable[[], dict], folder: Path | None = None) -> dict:
        """fn(), or its refusal or OS failure in the v1 failure shape (said, never a 500). A
        call that only reads (a plan) runs through this alone: it never waits for the lock."""
        try:
            return fn()
        except ViwoError as exc:
            return failure(exc)
        except OSError as exc:  # a read-only, vanished or open file: said, not a 500
            where = exc.filename or folder or self.workspace
            return failure(ViwoError("failed", f"{where}: {in_use(exc)}"))

    def locked_job(self, kind: str, folder: Path, fn: Callable[..., dict], writes=True, game=None):
        """fn(sink, cancel) runs as a job under the workspace lock."""
        where = {"workspace": folder, "game": game}
        run = lambda: self.job(kind, lambda jid, s, c: fn(s, c), where)  # noqa: E731
        return self.locked(run, folder, writes)


def in_use(exc: OSError) -> str:
    """Why an OS call failed, in words: Windows error 32 names who may hold the file."""
    if getattr(exc, "winerror", 0) == 32:
        return (
            "in use by another program (a preview playing it, a player or an editor): "
            "close it, then try again"
        )
    return exc.strerror or str(exc)


_STATE: dict[str, App] = {}
_GUARD = threading.Lock()


def get_app(ini: Path | None = None) -> App:
    with _GUARD:
        if "app" not in _STATE:
            _STATE["app"] = App(boot(ini), ini)
        return _STATE["app"]


def reset_app(app: App | None = None) -> None:
    """Tests: replace or drop the process-wide app."""
    with _GUARD:
        _STATE.pop("app", None)
        if app is not None:
            _STATE["app"] = app


DECISION = {"needsDecision": True, "options": ["new", "replace", "cancel"]}


def failure(error) -> dict:
    """The v1 failure shape from a ViwoError or a job's error dict (doc 4.1)."""
    info = error if isinstance(error, dict) else error.to_dict()
    return {
        "success": False,
        "error": info["message"],
        "code": info["code"],
        "hint": info.get("hint", ""),
    }


def path_param(d: Mapping, key: str) -> Path | None:
    """An absolute path from a request, else None: "" or a relative path would resolve against
    the server's own folder, which a request never names."""
    raw = str(d.get(key) or "").strip()
    path = Path(raw).expanduser() if raw else None
    return path if path is not None and path.is_absolute() else None


def existing(d: Mapping, key: str, what: str, folder: bool = True) -> Path | dict:
    """path_param that must name an existing folder (or file); the failure dict otherwise."""
    path = path_param(d, key)
    if path is not None and (path.is_dir() if folder else path.is_file()):
        return path
    given = str(d.get(key) or "").strip() or "(none given)"
    return failure(ViwoError("not_found", f"{what} not found: {given}", hint="an absolute path"))


def safe(fn: Callable[[], dict]) -> dict:
    """fn(), or its ViwoError as the failure shape."""
    try:
        return fn()
    except ViwoError as exc:
        return failure(exc)


def picked(chosen: Path | None, what: str) -> dict:
    """A picker's answer: the path, or the cancelled failure when the user closed it."""
    if chosen is None:
        return {**failure(ViwoError("cancelled", f"No {what} selected")), "cancelled": True}
    return {"success": True, "path": str(chosen)}


def request_from_payload(data: Mapping[str, Any], workspace: str = "") -> ExtractionRequest:
    """Map a v1-style /api/extract payload (doc 3.2) onto the request record."""
    raw = str(data.get("extractionType") or "auto").strip().lower()
    exts = data.get("selectedExts")
    selected = frozenset(str(e).lower() for e in exts) if isinstance(exts, list) else None
    plugins = tuple(str(p).strip().lower() for p in data.get("plugins") or ())
    policy = str(data.get("mixedPolicy") or "selected").lower()
    on_existing = str(data.get("onExisting") or "ask").lower()
    carve = str(data.get("carve") or "unknown").lower()
    mode = {"": ExtractionMode.AUTO, "auto": ExtractionMode.AUTO}.get(raw)
    if mode is None:
        mode = ExtractionMode.MIXED if raw == "mixed" else ExtractionMode.SINGLE
        plugins = plugins if raw == "mixed" else (raw,)
    return ExtractionRequest(
        game_path=str(data.get("gamePath", "")),
        workspace=workspace,
        selected_exts=selected or None,
        mode=mode,
        plugins=plugins,
        mixed_policy=MixedPolicy(policy)
        if policy in MixedPolicy._value2member_map_
        else MixedPolicy.SELECTED,
        plugin_options=dict(data.get("pluginOptions") or {}),
        on_existing=OnExisting(on_existing)
        if on_existing in OnExisting._value2member_map_
        else OnExisting.ASK,
        carve=CarveMode(carve) if carve in CarveMode._value2member_map_ else CarveMode.UNKNOWN,
    )
