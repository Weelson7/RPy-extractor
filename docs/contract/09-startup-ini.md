# 9. Startup wiring from an ini file

What ViWo loads at startup (OS layer, plugins, which backend is main or spare in each slot, tool
paths, server settings) is declared in one ini file (`viwo/core/wiring/ini.py`,
`viwo/core/wiring/boot.py`). A distro is an ini file. Parsing uses the stdlib `configparser`.

## 9.1 Files and precedence

```
startup.ini                  the active file (default; `viwo --ini PATH` picks another)
distros/<os>-<profile>.ini   generated (`viwo config generate`): 2 OS layers x the profiles
                             the built-ins name in their manifests, plus custom and mixed
```

Precedence, lowest to highest:

1. built-in defaults (slot defaults of doc 8.4, plugin defaults);
2. the one `base =` file named in `[startup]` (a single level; chains and loops are errors);
3. the ini itself;
4. global CLI flags, given before the command: `--os`, `--profile` (that distro's plugin set
   over the ini's), `--features a,b`, `--plugin <id>=on|off` and `--slot
   <slot>=<main>[,<spare>]` (both repeatable, for this run only, over the ini and the profile;
   `none` empties a place; an unknown id is said and the default used, as for the ini). After
   the command word `--slot` and `--plugin` are the command's own options.

The effective configuration, with the source of every value (`default`, `base`, `ini`, `cli`),
is returned by `viwo --json info` and `GET /api/distro`. `viwo --verbose <command>` also prints it.

## 9.2 Format

```ini
; UTF-8 (a BOM is tolerated). Comments start with ; or #, also inline.
; Booleans: on/off, true/false, yes/no, 1/0. Keys are case-insensitive.

[startup]
contract         = 1.1           ; optional; the major must match this ViWo
base             = distros/windows-mixed.ini
os               = auto          ; auto | linux | windows
profile          = mixed         ; renpy | unity | unreal | godot | custom | mixed
features         = extraction, sorting, merger   ; + capture, analysis (opt-in)
auto_install     = on            ; install missing pinned tools into third_party/ at startup
strict_preflight = off           ; on: `viwo serve` exits 4 when a plugin slot has no backend
av_exclusions    = on            ; workspace, source and temp skip the antivirus during a job
memory_limit     = 50            ; percent of the machine's memory ViWo's own process may take
                                 ; (0 to 95; 0 = no ceiling). Past it an allocation fails inside
                                 ; ViWo as one counted failure (MemoryError) and the machine stays
                                 ; up; a damaged file can otherwise ask for all of it. Windows: a
                                 ; job object, child tools left out; Linux: the soft data limit.
                                 ; The console says at start whether it holds.
                                 ; A child tool known to keep what it converts runs under a cap of
                                 ; its own (`ProcessRunner.run_capped`), held out of one budget:
                                 ; this share of the machine (`ctx.memory`; 50 % when 0). A run
                                 ; waits while the share is out, so the tools together never ask
                                 ; for more; a small run passes a large one for 15 s at most. WolvenKit's runs are sized
                                 ; to 2 GB by an estimate and get more only for a file that
                                 ; needs it or failed (doc 8).
                                 ; Around one doubtful read (a Unity MonoBehaviour with a rebuilt
                                 ; layout) the ceiling is what ViWo holds plus 1 GB (`memory_room`).
                                 ; It is the whole process's: such reads run one at a time (two
                                 ; jobs of `viwo serve` take turns), and one that fails is read a
                                 ; second time, measured afresh, before its script is given up,
                                 ; so what another job took meanwhile costs no fields. Another
                                 ; thread asking for more than that 1 GB in the same instant
                                 ; fails as one counted failure of its own stage.

[plugins]
generic     = on                 ; always on
overwatch   = off                ; built-ins are on unless switched off
custom_dirs = user_plugins       ; comma-separated, relative to the ini
hello       = on                 ; drop-ins are opt-in (also custom.<id> = on)

[slots]
; <slot_id> = <main> [, <spare>]      "none" leaves a position empty
unarchive.7z   = sevenzip-cli, py7zr
export.unity   = unitypy, assetstudiomod-cli

[slot_policy]
; <slot_id> = failover | main_only | supplement   failover (default): the spare runs when the
decode.audio   = main_only          ; main cannot; main_only: the spare is never bound, promoted
unarchive.7z   = supplement         ; or run; supplement: both run, the spare adds what the main
                                    ; left (unarchive, export, carve and decode slots; doc 8.2)

[tools]
; <dependency id> = path to the executable (relative to the ini); wins over third_party/
sevenzip = C:/Program Files/7-Zip/7z.exe
; a tool another program runs: the command line, the program first, quotes around a path with spaces
unluac = "C:/jdk/bin/java.exe" -jar "C:/tools/unluac.jar"

[hooks]
; your own commands around every job (9.5); `%VAR%` is read as written
timeout        = 60              ; seconds a hook may run (0 = no limit); killed past it, said
before_any     = echo %VIWO_JOB_KIND% starts
after_extract  = python tools/notify.py   ; before_<kind> | after_<kind> | before_any | after_any

[options.quickbms]
scripts = C:/tools/quickbms/scripts   ; plugin options; secrets are refused here

[server]
host      = 127.0.0.1
port      = 8081
workspace = viwo-data/workspace
merged    = viwo-data/merged
logs      = viwo-data/logs
temp      = viwo-data/tmp
```

`profile` in the ini is informational; `--profile` applies a profile's plugin set.

`[server] temp` holds one staging folder per running job (`viwo-<job>-*`), owned by the process
that made it (its id in `<folder>.owner` beside it) and removed when the job ends. A job that was
killed leaves its folder; the next extraction, capture or analysis removes every folder whose
owner no longer runs and says so (`Removed the staging folder a stopped run left: <name> (<n>
MB)`); a folder with no owner record is left alone until it has not changed for an hour
(`core/staging.py`).

## 9.3 Boot sequence

| # | Step | Failure behaviour |
|---|------|-------------------|
| 1 | `viwo` (or `Start.py` -> `viwo serve`) parses the global flags | usage error: exit 2 |
| 2 | load the ini and its base, validate, apply `--profile` / `--features` | bad file or contract major: exit 2 with the reason |
| 3 | locate `third_party/` next to the ini and activate its Python packages | - |
| 4 | select the OS layer (`auto` = host), check `is_supported_host()` | unsupported: exit 3 |
| 5 | register enabled built-ins, drop-ins and entry-point plugins; run `configure()` | a bad plugin is disabled and listed in the problems |
| 6 | bind slots: defaults + `[slots]`, tools from `[tools]` and `third_party/`, promotion | an unbound slot is a problem, not an error |
| 7 | `viwo serve`: run the preflight (checks; installs when `auto_install = on`), rebind | `strict_preflight = on` and a plugin slot unbound: exit 4 |
| 8 | start the HTTP server | port in use: a clear error |

The web UI's landing screen runs the same preflight as a job (kind `preflight`).

The check lists every dependency with its version. A tool installed in `third_party/` has its
pinned version; one found elsewhere is run with its backend's version command
(`Backend.self_check_args`), up to eight at a time (each is a process to wait for), said in the
list's order. A backend with no version command (a GUI such as x64dbg or Cheat Engine, a tool
that only prints its usage) is never started for a version: its version stays empty.

## 9.4 Validation

- Unknown sections or keys in `[startup]` / `[server]`: a problem, then ignored.
- An unknown plugin id, slot id or backend id, or a backend that does not serve the slot's
  family: a problem for that entry only; the default is used (`/api/distro` lists it).
- `contract` with another major: exit 2.
- A secret in `[options.*]`: refused with a problem (here and when SETTINGS writes the ini). An
  option is secret because its plugin declares it so (kind `secret`, doc 2.1); a key no built-in
  plugin declares (a drop-in's, an unknown plugin's, a misspelling) is taken as secret when its
  name contains `key`, `secret`, `password` or `token`. So `[options.android] keystore` (a path)
  and `key_alias` (a string) are kept, `keystore_password` is refused. A secret is given per run
  instead: `--option plugin.key=value` (extract, replay, unpack, repack) or the request's
  `pluginOptions` (the UI's secret fields).
- A `[hooks]` key that is not `timeout`, `before_<kind>` or `after_<kind>` (a job kind of doc
  12.3, or `any`), or a `timeout` that is no number: a problem, then ignored (60 s kept).
- Paths are relative to the ini's folder.
- `viwo config check FILE...` applies the rules strictly (file names of distros, known sections,
  plugins, slots and backends, no secrets) and exits 2 on any problem; a test keeps the generated
  distros in sync with the registry.

## 9.5 Lifecycle hooks (`[hooks]`)

A hook is a command line the user writes in `[hooks]`; ViWo runs it before and after each job
(`viwo/core/hooks.py`, fired by the job runner, `viwo/core/jobs.py`), in the CLI and the API
alike (owner, 2026-11-19).

```text
before_<kind> | after_<kind>   kind: every job kind of doc 12.3 (extract, survey, repack, patch,
                               mod, preflight, install, capture, dump, trace, hook, profile,
                               agent, record, analyze, cleanup, merge, indexes)
before_any | after_any         every job
timeout                        seconds a hook may run, default 60; 0 = no limit
order                          before_any, before_<kind>, the job, after_<kind>, after_any
environment                    VIWO_HOOK (the key), VIWO_JOB_ID, VIWO_JOB_KIND, VIWO_JOB_STATE
                               (running before; succeeded | failed | cancelled after),
                               VIWO_JOB_ERROR (the error code, "" when none), VIWO_WORKSPACE,
                               VIWO_GAME ("" when the job has none), over ViWo's own environment
```

- The command runs through the host's shell (`ProcessRunner.shell_command`, doc 1.1: Windows
  `cmd /d /s /c`, Linux `/bin/sh -c`) from the ini's folder, as written: `%VAR%` and `$VAR` are
  the shell's. In the ini a ` ;` or ` #` after a space starts a comment.
- Never a secret: the variables name the job, its folders and its state; no option of the job
  is passed, so a masked option stays masked.
- Every line a hook prints is an event of its job, `[HOOKS:<KEY>] line`: the CLI prints it on
  stderr with the job's progress, the API's console and the job's events hold it. A hook that
  exits non-zero, is not found (the shell's 9009 or 127) or cannot start, and one killed past
  `timeout` (the whole tree) or by the job's cancel, is a warn event: the job goes on and ends
  as it would without the hook (no gates). A failed job's after hooks still run, told its state.
- After hooks hear the workspace a job ended in when its result names one (an extraction into a
  new folder).
- Which work fires them: every job of the API (`App.job`, `App.locked_job`, `/api/extract`,
  `POST /api/jobs`, runbook steps); in the CLI `extract`, `replay` and the commands that are a
  job kind (`sanitize` as `cleanup`, `survey`, `repack`, `capture`, `dump`, `trace`, `hook`,
  `profile`, `agent`, `record`, `analyze`, `patch`, `mod`, `install`, `indexes`), each run as a
  foreground job. They do **not** fire for what is no job in either client: `info`, `slots`,
  `detect`, `unpack`, `diff`, `attach` (a tracked child, no job), `config`, `diag`, `workbook`,
  `serve`, a plugin's own commands, `repack --plan`, `patch --plan`, `mod check`,
  `analyze --list`; `runbook --run` fires them for each action step (each step is a job).

## 9.6 Relationship to the UI

- `GET /api/distro`: the effective ini with sources, the bindings (main, spare, promoted,
  unbound) and the problems.
- SETTINGS edits features, startup switches, plugins, tool paths, options and slots, writes
  `startup.ini` key by key (`viwo/core/wiring/settings.py`) and applies the change by reloading
  the runtime (`App.reload()`); a running job finishes on the bindings it started with. No
  restart.
