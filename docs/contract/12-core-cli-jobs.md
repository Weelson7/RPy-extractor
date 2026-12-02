# 12. Headless core, jobs and CLI

ViWo is a headless core with two clients: the CLI (`viwo`) and the web UI over HTTP. Every
capability is reachable from the CLI; the server is one front end.

## 12.1 Shape

- The core boots from the ini without a server (`viwo/core/wiring/boot.py` -> `Runtime`).
- Long work runs as a **job** with an event stream and a result; clients submit, follow events
  and read the result.
- Every CLI command has `--json` output (the envelope, 12.3b).

## 12.2 Core facade

```text
boot(ini_path, os_id, temp_root, profile, features) -> Runtime
Runtime
  config, os, plugins, slots, backends, bindings, temp_root, problems, disabled
  info() -> {os, osName, ini, contract, iniContract, features, sources, plugins, slots, problems, ...}
  dependency_report() -> [dependency item]          doc 4.2
```

Features (extraction, analysis, capture, repack, patch sets, mods, sanitizer, merger, survey,
installer) are module functions taking the runtime (`extract` in `core/pipeline/runner.py`,
`analyze` in `core/analysis/__init__.py`, `capture` in `core/capture/__init__.py`, `repack` in
`core/roundtrip.py`, ...); the API and the CLI call the same functions.

## 12.3 Jobs (`viwo/core/jobs.py`)

```text
Job       { id, kind, state, events[], result, error, created, started, finished }
state     queued -> running -> succeeded | failed | cancelled
summary   { id, kind, state, events (count), error, created, started, finished, elapsed }
kinds     extract survey repack patch mod preflight install capture dump trace hook profile
          agent record analyze search cleanup merge indexes
```

- Jobs run in worker threads; the server keeps the last 200 finished jobs in memory (run
  records stay on disk). The CLI runs the same code in the foreground (`JobRunner`): `extract`,
  `replay` and every command that is a job kind (doc 9.5 lists them) run as a job there too.
- **Hooks:** the job runner is the one lifecycle point: the `[hooks]` of the ini (doc 9.5) run
  before and after every job of either client, told its kind, workspace, game and state.
- **Run record:** a finished extraction writes the request (secrets as `<secret>`), the effective
  ini, the slot bindings, each tool's version and the result to
  `.extraction_metadata/runs/<job id>.json` (`viwo/core/records.py`). `viwo replay RECORD` re-runs
  it; with the same tools it gives the same workspace.
- **Concurrency:** one lock per workspace (doc 4.3). Writing jobs (extract, merge, cleanup apply
  and undo, repack, patch, mod, capture, analyze) hold it for their run, in the CLI as in the
  server (`cli_lock.py` `held`, `api/app.py` `locked_job`): the lock of the workspace they change,
  of the patched copy patch and mod write (mod pack: the copy it reads), and of the workspace a
  repack reads; a short curation call takes it at once. While another job or ViWo process holds
  it, each answers `busy` (409, CLI exit 1) naming the lock file and changes nothing; an owner
  that is gone does not block (doc 4.3). The game-folder guard runs before the lock is taken, and
  a folder with files ViWo did not make gets no lock file. What only reads takes no lock and runs
  meanwhile: a cleanup or repack plan, the status, a survey, a search.
- **Cancellation:** the job's `CancelToken`; the OS layer kills the tool's process tree.

## 12.3b Result envelope

Used by the envelope routes, `viwo --json` and job errors (`viwo/contracts/errors.py`).

```text
Envelope { ok, data, error, warnings[] }
Error    { code, message, owner, hint }        owner: "core" | plugin id | backend id
code     invalid_request | not_found | busy | unavailable | needs_key | needs_decision
         | failed | cancelled | refused | offline | internal
```

- Backend outcomes map onto `unavailable`, `failed`, `needs_key`.
- `refused` is for engineering refusals (workspace ownership, a path outside its root, a switch
  that is off); `needs_decision` asks for a choice (re-extraction, capture confirmation).
- `internal` is a programming error: the trace goes to the log, never into the response.

## 12.4 CLI (`viwo/cli.py`, `cli_args.py`, `cli_arms.py`, `cli_check.py`, `cli_extra.py`, `cli_dynamic.py`, `cli_patch.py`, `cli_search.py`, `cli_refs.py`, `cli_report.py`, `cli_changes.py`, `cli_lock.py`, `cli_format.py`)

Commands are grouped by arm; `viwo -h` lists them, `viwo <arm>` lists one arm, and
`viwo <arm> <command> ...` is the same as `viwo <command> ...`.

| Arm | Command | What it does |
|-----|---------|--------------|
| static | `survey FOLDER [--deep]` | read-only coverage report for a game or a library (a folder holding only folders, two or more of which hold a program of their own, or none does; one program in one subfolder is one game, as `bin/x64/`) |
| static | `detect GAME` | every plugin's detection |
| static | `extract GAME --workspace W [--plugin ID \| --mixed A,B] [--policy selected\|detected\|all] [--exts .png,.ogg] [--on-existing new\|replace\|cancel] [--option plugin.key=value] [--carve off\|unknown\|all]` | extraction run |
| static | `replay RECORD --workspace W [--on-existing ...] [--option ...]` | re-run a run record (secrets asked again) |
| static | `unpack ARCHIVE --out DIR [--slot SLOT] [--backend main\|spare\|ID] [--option ...]` | one archive (nested too; `--slot` forces one slot, no nesting) |
| static | `search TARGET (--text S \| --number N \| --bytes "48 8B ?? 05") [-i] [--widths 2,4,8] [--workspace W] [--max-hits N] [--per-file N] [--context N] [--signatures N]` | find a string, a number or a byte pattern in a workspace, a game folder or one file, read-only; each hit with its context, PE section/RVA/VA and a unique AOB; the report into `<W>/.search/` (doc 6.7) |
| static | `refs FILE (--text S \| --at OFFSET) [--value N] [--to M] [--window N] [--workspace W]` | in one executable: the code that refers to the strings holding S (or to a file offset), and the constants beside it as patch set entries (doc 6.10) |
| static | `report WORKSPACE [--no-save]` | what the newest extraction found, what can go back into the game and how, what is one way and why, what stopped (doc 6.8); saved under `.reports/` |
| static | `sanitize WORKSPACE [--recipe ID] [--apply] [--undo TOKEN]` | cleanup plan, apply, undo; recipes of phases 1-3, a lossy one applied only when named (doc 5) |
| static | `analyze GAME [--list] [--workspace W --target KEY] [--slot SLOT] [--set KEY=VALUE] [--open [HANDOFF]] [--timeout S]` | static analysis (doc 6) |
| static | `diff OLD NEW [--out DIR]` | function-level diff of two analyses |
| dynamic | `capture GAME --exe EXE --workspace W [--confirm] [--auto SECONDS]` | RenderDoc capture (doc 11) |
| dynamic | `dump (--pid PID \| --name NAME) --workspace W` | memory dump |
| dynamic | `trace (--pid \| --name) --workspace W [--functions GLOBS] [--seconds S]` | frida-trace (comma-separated globs, default `CreateFileW`; an empty list is refused) |
| dynamic | `hook (--pid \| --name) --script FILE --workspace W [--seconds S]` | the user's own Frida script in the running process, its lines relayed (doc 11.7) |
| dynamic | `agent GAME --exe EXE --workspace W [--copy DIR] [--timeout S]` | the engine's runtime agent |
| dynamic | `record --workspace W [--seconds S]` | system sound to WAV |
| dynamic | `changes snap\|diff\|list [NAME] --workspace W [--folder DIR]... [--registry KEY]... [--keep-mb N]` | snapshot folders and registry keys, then what differs now: files, their changed lines or byte ranges, registry values (doc 6.9) |
| patching | `repack WORKSPACE [--out DIR] [--plan] [--mode M] [--option plugin.key=value ...]` | patched copy with the edited files (doc 18); options as extract takes them, secrets too |
| patching | `patch GAME PATCHSET [--out DIR] [--plan]` | apply a patch set to a patched copy |
| patching | `patch GAME --status --out COPY`, `patch GAME --update [--plan] --out COPY` | after a game update: did the game change since the copy's sets were applied; each patch found again by its pattern, the copy rebuilt and patched (doc 18.8 UPDATE) |
| patching | `mod pack\|check\|apply GAME MOD... [--copy DIR] [--name N] [--requires A,B] [--after A,B]` | mod packages |
| patching | `isolate [list \| start \| status \| pause \| resume \| snapshot \| rollback \| locate \| dump \| patch \| undo \| deploy \| restore \| stop \| EXE] [--tier T] [--image I] [--domain D] [--kvmi-socket S] [--exe E] [--patchset P] [--base ADDR] [--name N] [--process NAME\|PID] [--program] [--wait S] [--hold S] [--guest-dir DIR] [--guest-user U] [--gpu] [--snapshot] [--memory MB] [--cpus N] [--network] [--headless] [--halted] [--accel A] [--fresh] [--efi] [--share DIR] [--pid N] [--list] --workspace W` | T4 isolation session (doc 11.8): no action lists the tiers; `start` boots a guest (or attaches a T3 domain) and holds it; the other actions rejoin it from another terminal (`locate` finds a program inside the guest, `dump --program` writes its modules); an executable instead of an action is the one-shot start, patch, close |
| system | `serve [--host H] [--port P] [--no-browser]` | web UI (also `python Start.py`) |
| system | `info`, `slots [--check]` | configuration, bindings, dependency status, backend self-tests |
| system | `install [ID... \| --all \| --game SLUG [--game-version V]]` | pinned tools (doc 10) |
| system | `config generate [DIR]`, `config check FILE...` | distros |
| system | `indexes update` | latest per-game indexes release |
| system | `diag [--out ZIP]` | logs, run records and tool status for a bug report, secrets stripped |

Global flags: `--ini PATH`, `--os auto|linux|windows`, `--profile P`, `--features a,b`,
`--json` (envelope on stdout and nothing else there: while the command runs, the process's
stdout is pointed at stderr, so a native library or a child tool that prints cannot break the
document; progress stays on stderr), `--quiet` (no progress lines),
`--verbose` (also the effective ini and bindings). Bare `viwo` prints a short guide with the
philosophy paragraph. Plugins add commands (`cli_commands()`; drop-ins only with `"cli": true`).

Exit codes: 0 ok; 1 failed or not found; 2 bad request, bad config or a decision needed; 3
refused (containment, switch off, unsupported OS layer); 4 strict preflight failed; 130
cancelled (Ctrl+C). Errors print `viwo: <code>: <message>` and a hint; every envelope warning is
printed in text mode.

## 12.5 HTTP as a client of the core

- `/api/extract` submits an `extract` job and waits for it (the UI's request stays open).
- `POST /api/jobs {kind, params}` runs the same handler as the kind's own route for every kind of
  12.3 except `merge` and `indexes` (`viwo/api/handlers_jobs.py`); unknown kinds answer
  `invalid_request` with the list.
- `GET /api/jobs`, `GET /api/jobs/<id>`, `GET /api/jobs/<id>/events?from=N` (polling),
  `POST /api/jobs/<id>/cancel` (the only cancellation route).
- Curation actions (sorting, trash, rename, clear trash, keep selected, save remaining) are
  synchronous calls under the workspace lock (`App.locked`); switching the active workspace
  changes no file and takes none, converting a folder (`/api/workspace/adopt`) holds it.

## 12.6 Packaging

- Python 3.10+ (`requires-python`; owner, 2026-11-19: it must run on 3.10), `pyproject.toml` with the `viwo` console script; optional
  extras `unity`, `sevenzip`, `renpy`, `lz4`, `patch` (capstone), `runtime` (frida-tools,
  soundcard), `dev` (ruff). Without them the same packages install as hash-locked pins into
  `third_party/python` (doc 10).
- Release artifacts (built by `.github/workflows/release.yml` on a `vN.0.0` tag or by hand):
  wheel, sdist and the portable Windows bundle `ViWo-<version>-windows-x64.zip`
  (`packaging/build_portable.py`: `viwo.exe`, no Python needed; tools install next to it).
