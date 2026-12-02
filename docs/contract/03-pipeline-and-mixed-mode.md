# 3. Extraction pipeline, routing and mixed mode

## 3.1 Stages

`viwo/core/pipeline/runner.py` runs these in order (`_stages`).
Every stage sends progress events with its stage name and checks the cancel token between files.

| Stage | Owner | What happens |
|-------|-------|--------------|
| PREPARE | core | resolve the workspace by the ownership rule (doc 4.3); refuse a workspace that is the game folder, lies inside it or holds it, and a temp folder inside it (`pipeline/guard.py` `guarded`, see below); snapshot the game folder; create staging and scratch |
| PROBE | core | build one `FolderProbe` |
| DETECT | core + plugins | `detect()` on every enabled plugin, then `select_plugins()` (3.3) |
| UNPACK | core + `unarchive.*` slots | identify each file (suffix, magic, head and tail, embedded chunks), unpack recursively to depth 10; each archive goes to its slot's main, then spare (doc 8.2) |
| EXPORT | plugins | each selected plugin's `export_slot()` into its own staging folder (`pipeline/export.py`). After a wrapper (`.asar`, `package.nw`; an Android `.apk`, `.obb`, `.xapk`/`.apks`/`.apkm`, and an APK inside a bundle: a wrapper inside wrappers only) is unpacked, detection reruns once on its content; the strongest engine there (confidence >= `mixed_threshold`, not already selected) exports from it. One export per engine per run: an engine already exported from an APK is not exported again from its OBB, whose files are still collected and whose archives are unpacked |
| CARVE | core | the signature carver over files nothing else recognized (`carve = unknown`, default: code files and the suffixes and names an exporter claims are left out) or over those as well (`all`); a file of a known format, one a slot identifies and one under the minimum size is never carved; archives found inside are unpacked |
| COLLECT | core | **copy** from the game's source roots and **move** only from staging into the `<ext>/` layout, filtered by `selected_exts` on what ends up in the workspace (a source a bound decoder turns into a chosen type is collected and decoded first; the files of other types are then left out and counted in one warning); dedupe by size and content hash; collision names `name__N.ext`; write the provenance map. A file the OS refuses to read is skipped and named in a warning, also when the refusal comes between its hash and its copy (an antivirus taking it): no partial copy is left and the run goes on; a refusal on the workspace side stops the run. A staging file whose copy landed whole but whose original stays held is collected (staging goes with the run). DECODE runs inside COLLECT: `decode.*` slots write viewable copies next to the originals (`--option core.decode=off`, `core.decode_video=on` for Bink) |
| VERIFY | core + plugins | archive and game-folder checks (a changed game folder is a warning), then each plugin's `verify_report()` |
| REPORT | core | run record in `.extraction_metadata/runs/<job id>.json`, the result (3.5) |

Analysis is never a stage of an extraction (doc 6). The sanitizer is a separate tool (doc 5).

**Parallel stages and the worker budget** (`pipeline/pool.py`, owner). Work that is independent
per file or per batch runs on one pool of workers: 80 % of the logical processors the process
may use, counted when a stage starts, on any OS (`VIWO_WORKERS` overrides). Results are taken
in the items' order, so names, provenance and the report are the same on every run; a cancel
starts nothing more. On the pool today: the search for nested archives among the files just
unpacked (UNPACK: one round per nesting depth; a round of 200 files or more is announced and
counted, stage `identify`); the parts of a batch decoder (DECODE: WolvenKit's parts of 600
files, each its own process and folder, as many at once as the workers and the memory
budget allow (doc 9.2: a capped tool holds its cap out of ViWo's share while it runs, and
waits while the share is out); a tool that writes its own files on first use runs its
first run alone and sees to that itself; each part says its runs, their time and how long
they waited for memory); the per-file decoders; the members of an RDAR archive (read, inflated and written
several at once, their names given in the members' order first); CARVE (the check for
files nothing recognizes, then the carving, its folders numbered in the files' order);
COLLECT's hashing (the files are then placed one at a time, in order). A plugin reaches the pool as
`ctx.each(fn, items, cancel)` and the memory budget as `ctx.memory` (never by importing the core); without a pool it runs one at a
time. At most twice the worker count of results wait for their reader. What writes the workspace (COLLECT's moves) stays one writer: files are created and renamed no faster by several threads than by one. COLLECT asks the file system once for what a run can know: a group folder is made at its first file, the names in it are listed once (Windows; elsewhere each name is asked, since only the file system knows whether it tells `A.png` from `a.png`), a file's size comes with its hash, and a file already there is hashed once however many copies of it arrive.

**Said as it happens** (owner): a stage says what it starts (what, how many, on how many
workers) and nothing runs for more than a few seconds without a counted progress line. When
the work moves to another stage, the one it leaves says how long it took (`unpack took 8 min
02 s`), and the run closes with its total and the time per stage (`Time: ...`). The CLI puts
the time of day before every progress line; WolvenKit's own output is relayed as it comes.

**The game-folder guard** (`pipeline/guard.py` `guarded`). It is the one way a writer gets the
folder it writes into, and it always runs first, before any lock, claim, copy or work: the
extraction's and the capture's workspace, the patched copy of repack, patch, mod apply and the
runtime agents (`roundtrip.prepare_copy`, also when it reuses a copy), the analysis workspace
(`analysis._pick`, the gate of every analysis run and handoff), the attach tools' workspace,
every dynamic run's `.runtime/` (`capture/runtime.py` `run` and `runtime_dir`) and the
sanitizer's workspace. With the game known, the folder must not be the game folder, lie inside
it or hold it (ViWo's temp folder may hold it). No marker switches it off: an install that a
patched copy was copied over carries `.viwo-patched/` and is still the game. Every game the
guard is given this way is **remembered** (`viwo-data/games.json`, beside the temp folder, the
1000 most recent; a register that cannot be written is a warning in the log, never a failed
run). With or without a game the guard then compares the folder with the games it knows
without being told (`outside_games`): a run's own game path never makes another game
writable, so a game ViWo was given stays read-only whichever game a later run is about. A
folder that is one, lies in one (a new or empty folder included) or holds one is refused
whatever marker it carries: every remembered game; a Steam library (`steamapps` in the path,
or held by the folder); an install whose root carries its store's marks (Epic's `.egstore/`,
GOG's `goggame-*.info`), the folder itself or a parent; a patched copy, the folder itself or a
parent. One exception: the target of a patched copy (repack, patch, mod apply, the runtime
agents) may itself be a patched copy, which is reused or patched in place; its own marker, the
store marks copied with the game and its own entry in the register (a copy extracted to check
it is remembered) do not refuse it, but a folder inside it, or a workspace that is one, is
refused. Without a game (dump, trace, hook, profile and record take a process id; sanitize
takes a workspace; `viwo unpack --out` and `viwo diff --out` take an output folder) a folder
holding files of its own that is no ViWo workspace is refused too (a game or the user's own
files: ViWo cannot tell them apart). `diff --out` may hold its own two files from an earlier
diff; `unpack --out` must be new or empty besides. The writers that take a target of their own
run `outside_games` on it: the search report folder (doc 6.7), the isolation session's
workspace (`.runtime/isolation/`, doc 11.8), the media merger's output folder, save-remaining's
destination, a folder converted into a workspace (doc 4.3), a mod zip (doc 18) and the
diagnostics zip; so does every API call that writes into the active workspace (trash, restore,
delete, sort, cleanup), so a workspace made inside a game before it was known is not written
either. What stays out of reach: a game ViWo was never given, from no store with marks, that is
no patched copy. A remembered folder that is no game (a library root given as the game) is
named in the refusal's hint with the register to remove it from. The API runs the same guard
before it claims a workspace or takes the lock of a patched copy. A refusal is `refused` (CLI
exit 3) and names the folder, why, and what to choose instead.

## 3.2 Request

```text
ExtractionRequest
  game_path, workspace
  selected_exts       frozenset[".png", ...] | None
  mode                auto | single | mixed
  plugins             (ids...)
  mixed_policy        selected | detected | all
  mixed_threshold     0.5
  plugin_options      { plugin_id: { key: value } }      CLI --option plugin.key=value
  on_existing         ask | new | replace | cancel       doc 4.3
  carve               unknown | all | off
```

The `/api/extract` payload maps onto it (`viwo/api/app.py`): `gamePath`, `selectedExts`,
`extractionType` (missing/`""`/`auto` = auto; a plugin id = single; `mixed` = mixed with
`plugins`), `mixedPolicy`, `pluginOptions`, `onExisting`, `carve`.

## 3.3 Plugin selection (`viwo/core/pipeline/select.py`, a pure function)

1. Run order: confidence (highest first), then priority (highest first), then plugin id.
2. By mode:
   - **auto:** the best plugin other than `generic` with confidence above 0;
   - **single:** the requested id;
   - **mixed / selected:** the requested ids, in run order;
   - **mixed / detected:** every plugin with confidence >= threshold;
   - **mixed / all:** every enabled plugin.
3. An unknown or disabled id in single or mixed mode is refused with `invalid_request` (exit 2).
4. If nothing was chosen: `generic` if enabled, else the best plugin. The result is never empty.

## 3.4 Mixed mode

- **Unpack:** the `unarchive.*` slots of all enabled plugins are combined. Two plugins claiming
  one suffix is a boot problem naming the winner (longest suffix, then registration order); the
  ini decides by switching one plugin off.
- **Export:** each plugin exports into its own `staging/<id>/`.
- **Collect:** once, from all source roots (overlaps removed with `os.fs.path_key`) and all
  staging folders.
- **Failure isolation:** a plugin failing in export or verify is recorded in `plugins[].error`
  and its warnings; the others still run. The run succeeds when COLLECT completes.
- **Result:** `extractorType: "mixed"`; `detection` from the first plugin in run order; one
  `plugins[]` entry per selected plugin.

## 3.5 Result payload

`result` of `/api/extract`, `viwo extract --json` and the run record (`ExtractionResult.to_legacy_dict`):

```text
success archivesFound archivesExtracted scannedFiles copiedFiles copiedByExt
checks{ok, warnings} logs extractorType detection{type, confidence, evidence}
mode byBackend runRecord workspace carvedFiles movedFiles inventoryItems
collectedFromInventory contractVersion manifestsPath error?
plugins[] { id detection exported exportedByKind exportedByTool inventoryCount
            verifyPassed backend warnings error }
```

Meanings in doc 0.4. The first ten keys are the v1 set (`LEGACY_RESULT_KEYS`) and are always
present.

## 3.6 Combination testing

| What | How | Where |
|------|-----|-------|
| Selection, every combination | every non-empty subset of the plugins x the three policies x synthetic detections, plus property tests with random confidences | `tests/test_mixed.py` |
| Pipeline, pairwise | real runs with fake backends for every pair of plugins and each single plugin | `tests/test_mixed.py` |
| OS layers | the suite runs on the Linux and Windows CI runners; tools are faked, the OS layer never is | `tests/test_os_layer.py` |

Invariants checked in pipeline runs: the selection is non-empty, has no duplicates and stays
inside the subset; run order does not depend on arrival order; writes happen only under staging
and the workspace and the game folder's hashes are unchanged; `result` holds every v1 key and one
`plugins[]` entry per selected plugin; a re-run gives an identical workspace.
