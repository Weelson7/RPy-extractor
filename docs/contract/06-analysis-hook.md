# 6. Static analysis arm

Analysis of a game's code and bytecode: what the plugins propose, which analyzer runs, where the
output lands (`viwo/contracts/analysis.py`, `viwo/core/analysis/`). Every analyzer reads a
**copy** of its input and never launches, attaches to or writes into the game. Analysis is its
own job kind (`analyze`), never a stage of an extraction. A decompiler that turns one file into
one readable file inside an extraction is a DECODE slot instead (`decode.rpyc`, doc 8).

Switch: `analysis` in `[startup] features` (off by default; a capability switch because the
tools are large, not a gate). Off, a run is refused with the hint to enable it; listing targets
works either way. Entry points: `viwo analyze`, `viwo diff`, `GET /api/analysis/targets`,
`POST /api/analysis/run|open|diff`, ANALYSIS. Content search (6.7) belongs to this arm too and
needs no switch: `viwo search`, `POST /api/search`, SEARCH.

## 6.1 Targets and analyzers

```text
AnalysisTarget  (WHAT; from EnginePlugin.analysis_targets(probe))
  key     stable, filesystem-safe (target_key(path))
  kind    native_binary | dotnet_assembly | il2cpp | python_bytecode | gdscript_bytecode
          | script_vm | memory_image | jvm_bytecode
  paths   primary file first, companions after
  owner   plugin id or "user";  label;  hints { engine_version, arch, ... }
          arch: the ELF image's machine as an Android ABI name (arm64-v8a, armeabi-v7a,
          x86_64, x86) or elf-<machine> (`backends/elf.py` elf_abi)
  layout  where a tool expects each path, relative to one folder (POSIX, one per path): the
          engine's own structure, declared by the plugin that proposes the target; empty = the
          paths as they are. Core rebuilds it from the copied inputs (`laid_out`, every place
          through `safe_member` and `inside`) and knows no engine's structure itself.

TargetNote  (what a plugin saw but cannot propose as it is: a half pair, an encrypted file)
  owner, text   returned by analysis_targets among the targets; listed with them as
                `problems` (API, `viwo analyze --list` data and warnings, ANALYSIS), never run

Analyzer (HOW; a backend in an analysis.* slot)
  kinds                 the target kinds it accepts
  analyze(target, ctx) -> Outcome      ctx: ExtractionContext, staging = the output folder
```

The kind picks the slot: `analysis.<first word of the kind>` (`native_binary` ->
`analysis.native`). A target also lists `extras`: the other bound analyzers that accept its
kind (`viwo analyze --slot analysis.protector`, one button per extra in ANALYSIS).

| Plugin | Targets |
|--------|---------|
| generic | executables up to two folders down (`native_binary`); Lua bytecode chunks (`\x1bLua`, `script_vm`); Windows minidumps (`MDMP`, what `viwo dump` writes: `memory_image`) |
| unity | `GameAssembly.dll` + `global-metadata.dat` + the player exe (`il2cpp`, with the player's layout for Cpp2IL: `<Game>_Data/il2cpp_data/Metadata/`); an Android build (`plugins/unity/apk.py`): one `il2cpp` target per `libil2cpp.so` (key `il2cpp-<abi>`, the ABI from its ELF header in the label and `arch`) with the nearest `global-metadata.dat`, no layout, the Unity version (`engine_version`) from the header of the nearest `globalgamemanagers`, `data.unity3d` or `.assets` file; found in an unpacked APK, an unpacked bundle or app bundle (the ABI split's code pairs with the base's metadata) and an extracted workspace (files grouped by extension); notes for metadata without a binary (an Android one: under `assets/bin/Data/`, or beside `libunity.so`), a binary without metadata, an ABI whose libraries lack `libil2cpp.so`, metadata not starting with `AF 1B B1 FA` (still a target) and no Unity version found; `Assembly-CSharp.dll` (`dotnet_assembly`, a Mono APK's `assets/bin/Data/Managed/` too) |
| android | every ELF `.so` under `lib/<abi>/`, or anywhere beside an unpacked binary `AndroidManifest.xml` (a workspace's `so/`): `native_binary`, key `<abi>-<name>`, label and `arch` hint from the ELF header, preferred ABI first, at most 50 (the rest counted in a note) (`plugins/android/native.py`) |
| unreal | `*-Shipping.exe` with any `.usmap` (`native_binary`) |
| godot | every `.gdc` (`gdscript_bytecode`), engine version from the executable |
| renpy | every `.rpyc` (`python_bytecode`) |
| android | the dex files (`dex\n` header) of each folder as one target, decompiled together (an unpacked APK's `classes*.dex`; a workspace's `dex/` group, where the extraction puts every APK's dex side by side); each `.apk` that is an APK by content and holds `classes*.dex`, as it is (`jvm_bytecode`) |
| java | each `.jar`/`.war`/`.ear` (a zip) as it is; every loose `.class` (`CAFEBABE`) as one target, `java-classes`, at most 20,000 (more are named in its label) (`jvm_bytecode`) |

The android and java plugins leave out what lies under a dot folder (a workspace's trash,
metadata and earlier results).

The output folder of one run is itself a game folder for `--list`: Cpp2IL's stub
`Assembly-CSharp.dll` becomes a `dotnet_assembly` target, so IL2CPP games get C# stubs in two runs.

## 6.2 Analysis slots

Every backend declares `license` (GPL/AGPL => `isolation = "subprocess"`), `network` and
`parses_untrusted_in_process`.

| Slot | Owner | Backend (tool) | Output |
|------|-------|----------------|--------|
| `analysis.native` | core | `ghidra-headless` (Ghidra 12.2 on Temurin JDK 25) | `functions.csv` (address, name, size, mnemonic fingerprint), `decompiled.c`, `strings.txt`, `symbols.tsv`; Ghidra's FID signatures run inside the analysis |
| `analysis.memory` | core | `ghidra-headless` (the same backend; Ghidra imports a minidump through its own dump loader, `ghidra.file.formats.dump.DumpFileLoader`, the process's modules where it had them) | the same four files |
| `analysis.dotnet` | core | `ilspycmd` (ilspycmd 11.2 on the pinned .NET) | a C# project |
| `analysis.il2cpp` | core | `cpp2il` (Cpp2IL 2022.1 pre-release 21, Windows): a target with a layout is a player folder (`--game-path`, Cpp2IL reads the version itself); one without (Android) runs with `--force-binary-path`, `--force-metadata-path` and `--force-unity-version` from its `engine_version` hint; the `unity_version` option (`--set`, ANALYSIS RUN OPTIONS) forces that form for any il2cpp target; no version and no layout: the run fails and says to give one | stub assemblies (`dummydll`) |
| `analysis.script` | core | `unluac` (on the pinned JDK) | Lua source |
| `analysis.jvm` | core | `jadx` (jadx 1.5.7, Apache-2.0: its jar run as `jadx.cli.JadxCLI` on the pinned JDK with its launcher's JVM options; dex, apk, jar, war and class in) | `sources/<package>/<Class>.java` and `classes.txt` (one line per source file); code only (`--no-res`: the resources are the extraction's) |
| `analysis.python` | renpy | `unrpyc-analyze` (unrpyc 2.0.4) | `.rpy` source |
| `analysis.gdscript` | godot | `gdre-decompile` (GDRE Tools; bytecode revision from the option, the executable or the `.gdc` header) | GDScript source |
| `analysis.protector` | core | `die` (Detect It Easy 3.21 `diec`; accepts native, dotnet, il2cpp) | `identify.json`, `identify.txt`; packers and protectors named in the notes |
| `analysis.emulate` | core | `unicorn-emulate` (Unicorn 2.1.4, worker) | `result.json` (status returned/limit/import/fault, return value) and dumped buffers |
| `analysis.symbolic` | core | `angr-symbolic` (angr 9.2.223, worker, on demand) | `result.json` and solved buffers |

Every run also writes `record.json` beside its output: target, backend used, artifacts, notes,
fallback, finish time and the run-record context (effective ini, bindings, tool versions).

**jadx.** One run per target takes all its inputs at once (their copies' folder when there are
several, so no command line overruns), so the references between an app's dex files resolve.
The log says what goes in, relays jadx's progress and its error lines (each names the method it
failed on; stack frames are left out; past 40 error lines the rest are counted and the count is
a note), and ends with `N classes as Java source from M input(s) in T s`. jadx's own error count
(`finished with errors, count: N`) or a non-zero exit makes the result **partial**, said as a
warning and a note (`partial: ...`: what jadx could not decompile is a `JADX ERROR` comment in
that class's source). No Java source at all is a failure with jadx's last lines.

**Worker tools (A4).** Unicorn and angr are pip pins ViWo never imports (`tools.json` `workers`,
`viwo/core/workers.py`): installed into a fresh `third_party/<id>/` and swapped in, run as
`python -I viwo/data/workers/<script>`. Options (`viwo analyze --slot analysis.emulate --set
KEY=VALUE`, or the API's `options`): `start` (`0x<va>` | `rva:0x<rva>` | `export:<name>`), `args`
(`<int>` | `hex:<bytes>` | `file:<path>` | `zeros:<n>` | `sym:<n>`), `dump` (`argN:<size>`),
`max_insns` (default 1,000,000); `find` and `avoid` for symbolic runs. The image is mapped at its
preferred base; a call into an import stops the run and names the import. A worker that crashes
still reports a result.

**Version diff (A3).** `viwo diff OLD NEW` / `POST /api/analysis/diff` compares two
`.analysis/ghidra-headless/<key>/` folders of one binary from two game versions: unique names
pair first, then unique mnemonic fingerprints (unnamed and overloaded functions, across
relocation); each pair is `same` or `changed`, the rest `added` or `removed`. Output
`diff.json` and `diff.txt` in `.analysis/diff/<old>--<new>/` (the CLI derives it from NEW's
folder unless `--out` is given; the API uses the active workspace).
BinDiff has no pinnable release; the diff is ViWo's own.

## 6.3 Handoffs from a target (doc 8.3a)

A target offers every bound static handoff (`handoff.*`) that accepts its kind, the kind's own
first: `handoff.native` (Continue in Ghidra: opens the project of the headless run).
`viwo analyze --open [HANDOFF]`, `POST /api/analysis/open`. Nothing in the static arm runs the
game: x64dbg and Cheat Engine work on the game itself and are the dynamic arm's attach tools
(`attach.*`, doc 11.2), offered on the same targets from RUNTIME and `viwo attach`.

## 6.4 Ghidra specifics

- Invocation: `analyzeHeadless <projectDir> <name> -import <copy> -postScript ViwoExport.java
  <out> -scriptPath viwo/data/ghidra`; Windows batch files run through `cmd /c call`.
- The project lives beside the workspace in `<workspace>.ghidra/<key>/` (Ghidra refuses project
  paths containing a dot folder); the GUI handoff opens it by starting the JVM directly, so the
  window is a tracked child.
- Ghidra is pinned `on_demand`: installed by `viwo install ghidra`, SYSTEM, or by itself when
  the `analysis` feature is turned on (the main backends' missing tools install as one
  background job, `core/preflight.py` `feature_tools`), never by the startup preflight.
  First-run prompts (user agreement, tips) are pre-answered without overwriting a user's own
  choice; the x64dbg and Cheat Engine attach tools (doc 11.2) pre-answer theirs only in ViWo's
  own copy under `third_party/`, and say so when the tool is the user's own install.
- Timeout: `viwo analyze --timeout` (default 4 h); cancel kills the tree.

## 6.5 Rules

- Output goes only to `<workspace>/.analysis/<backend id>/<target key>/`, emptied before a rerun,
  never into the extension groups.
- The input is a copy: the game folder and the original binary are never written.
- `memory_image` targets are the Windows minidumps of a folder given as the game, the folder
  `viwo dump` wrote (`<workspace>/.runtime/dump/<pid>-<stamp>/`) or any other: the generic
  plugin proposes every `.dmp` that starts with `MDMP`, and `analysis.memory` (Ghidra) takes
  them. Like every analysis, the workspace may not hold the folder given as the game: analyse a
  dump into another workspace. A dump folder inside a ViWo workspace is never remembered as a
  game (doc 3.1). The Linux dump (`<pid>.mem`, every readable mapping back to back, and
  `regions.json`) is no target: no pinned tool reads that layout. The extras of a kind are the
  other analyzers: the kind's own backend bound to another slot (Ghidra) is not one.
- The UI states once that the user is responsible for having the right to analyse the binaries
  (information, never a refusal).

## 6.6 API

`GET /api/analysis/targets?gamePath` -> `{targets (with extras and handoffs), enabled, problems}` ·
`POST /api/analysis/run {gamePath, targetKey, slot?, options?}` -> job of kind `analyze` under the
workspace lock · `POST /api/analysis/open {gamePath, targetKey, handoff?}` · `POST
/api/analysis/diff {old, new}` (synchronous). Cancellation through `POST /api/jobs/<id>/cancel`.

## 6.7 Content search

"Find the thing I want to change": a string, a number or a byte pattern anywhere in a
workspace's extracted files, a game folder or one file such as an exe or a dll
(`viwo/core/search.py`, the needles in `viwo/core/search_query.py`). A job of kind `search`; it
only reads, takes no workspace lock and runs nothing.

- **Queries.** Text is tried as UTF-8, UTF-16LE and UTF-16BE, case-sensitive or in any case
  (every letter in its single-character lower and upper forms, in any script; no accent
  folding). An integer (`100`, `-5`, `0x64`) is tried in every width of `--widths` that holds it
  (default 2, 4 and 8 bytes; 1 byte only when asked, since a single byte is found nearly
  everywhere), little- and big-endian, unsigned or, for a negative value, signed (`u16le`,
  `i32be`...; equal byte forms are tried once under both names). A number with a point or an
  exponent is a float, tried as 32- and 64-bit in both byte orders (the 32-bit form is the
  nearest single-precision value, matched exactly). A byte pattern (`48 8B ?? 05`, `??` = any
  byte) is parsed and matched by the patch sets' own parser and regex (`patchsets.aob`). The
  report names every encoding tried and, in `query.notes`, what was not tried and why. One
  needle spans at most 64 KiB.
- **Where.** A file; a folder carrying the workspace marker (its top-level dot entries left
  out: trash, metadata, earlier results); any other folder, walked whole without following links.
  Paths in the report are relative to what was searched, POSIX.
- **Reads.** A read asks for what is left of the file (at least 64 KB, at most a chunk), never a
  whole chunk of a small file: Python sets the asked size aside for each call, and a workspace of
  thousands of small files took a minute to search instead of a second.
- **How.** Each file streams in 8 MB chunks overlapping by the longest needle less one byte, so
  a match across two chunks is found once and memory stays at one chunk; overlapping matches all
  count (as a patch set counts them). Cancellation is checked between chunks and files.
- **Caps** (`--per-file`, default 100; `--max-hits`, default 1000). A cap is said (a warning and
  `capped[] {file, at, overall}`) only when it drops a hit: the file stops at the first hit not
  kept; the overall cap ends the search and names the files left unsearched.
- **Never silent.** A file or folder that cannot be read is in `unreadable[] {file, error}` and
  named in the log (the first 20; the count of the rest is said).
- **Each hit** `{file, offset, length, encoding, before, match, after (hex), text (printable),
  patch {file, offset, original}}`; in a PE also `{section, rva, va}` (`patch_tools.pe`,
  `address_of`; null outside every section: the headers, an overlay); for the first
  `--signatures` hits of a file (default 8) `signature {pattern, at}`, the unique AOB of
  `patch.sig` (`patch_tools.signature`, read through a mapping of the file), or `{error}` when
  none of up to 64 bytes is unique. `signature` counts overlapping occurrences, as a pattern
  matches, so the AOB resolves to exactly that hit. A hit's `patch` or signature plus the bytes
  you want is a patch set entry (doc 18.8); its `file` is relative to what was searched.
- **Report.** `{target, kind, query {kind, value, tried, notes}, limits, files, searched, bytes,
  hitCount, filesWithHits, capped, unreadable, warnings, seconds, hits, saved}` written to
  `<workspace>/.search/<stamp>-<kind>.json`. The workspace is `--workspace` (CLI) or the active
  one (API); without one, the workspace searched or the one holding the target. It is never the
  folder searched or inside it (unless that is a workspace), never a game the guard knows (doc
  3.1), never a folder of someone else's files; a new or empty one is claimed. The CLI without
  any says the results were not saved; the API with an active workspace that cannot take them
  still searches and says so in `warnings`.
- **Progress.** `Searching N file(s), X MB in <target> (<kind>): <query>`, then `Searched files:
  i / N (H hit(s), read / total MB)` at most once a second, a file of 64 MB or more by name with
  its own MB count, and `Searched n of N file(s), X MB in <time>: H hit(s) in F file(s)`.

API: `POST /api/search {target, kind: text|number|bytes, value, ignoreCase?, widths?, perFile?,
maxHits?, context?, signatures?}` -> the report plus `jobId` (`viwo/api/handlers_search.py`);
also `POST /api/jobs {kind: "search"}` and a runbook step. CLI: `viwo search` (doc 12.4).

## 6.8 Workspace report

"What happened, and what can I do with it" in one page (`viwo/core/report.py`,
`report_text.py`). It reads the newest extraction's run record, the provenance map and the
bindings, and nothing else; it runs no tool and changes no file but its own.

| Section | What it says | From |
|---------|--------------|------|
| head | the game, the workspace, when and by which ViWo it was extracted, the engine plugins with their confidence | run record |
| What came out | files in the workspace, archives unpacked of those found, counts by type and by unpacker | run record |
| What you can change | per type folder, how many files can go back into the game and how many are one way; each way and each reason once, with its count | provenance + bindings |
| What can be read as code or patched | every analysis target (doc 6.1) with the tool bound for its kind, or that none is | plugins + bindings |
| What the run said, and what stopped | every warning of the run, each plugin's error, each slot of the run's plugins with no tool | run record + bindings |

A file **can go back** when it is a loose game file (replaced in the patched copy), a member
whose container has a bound packer, or a decoded view whose slot encodes and whose source can go
back (doc 18). It is **one way** otherwise, with the reason: an export, a decoder that only
reads (its `one_way` text), a container with no packer or whose packer has no tool. When the
game folder is gone, nothing can go back (the patched copy is made from it) and that is said.

Surfaces: `viwo report WORKSPACE [--no-save]` (doc 12.4), `POST /api/report {}` on the active
workspace (answers the data, the text and where it was saved), WORKSPACE > REPORT. The text is
Markdown, saved as `<workspace>/.reports/report-<stamp>.md` with its data beside it
(`.json`); `--no-save` prints only.

## 6.9 What changed

"Change it in the app, then show me what changed": where does a program keep the setting I just
flipped (`viwo/core/changes.py`, `changes_registry.py`). Two looks at the same places and their
difference; nothing is injected, attached or written outside the workspace.

| Step | What happens |
|------|--------------|
| SNAP | for each named folder: every file's size, time and sha256, and a copy of each file up to `--keep-mb` (default 8) so its changed bytes can be shown later; links are not followed. For each named registry key (Windows): every value of its tree, read only. Saved as `<workspace>/.changes/<name>/` (a snapshot taken again replaces it) |
| (the user changes one setting in the running program) | |
| DIFF | the same places read again: files `added`, `removed`, `changed`; for a changed file whose bytes were kept, its **byte ranges** (`offset`, `original`, `patched`: the fields of a patch set entry, doc 18.8; runs closer than 8 bytes joined, at most 200 per file, a length change as one range to the end) and, when it is text, its **changed lines** (`-` before, `+` now); registry values `added`, `removed`, `changed` with old and new data. Saved beside the snapshot as `diff-<stamp>.json` |

Never silent: a folder or subkey that cannot be read, a file in use, more than 200,000 files or
50,000 values (the rest not read), a file too large to keep (its change is said, its bytes are
not shown) are each named in the answer's warnings. There is no registry off Windows: a key
asked for there answers `unavailable`. Process memory is not compared: that is Cheat Engine's
value scan (doc 11.6), opened from RUNTIME.

Surfaces: `viwo changes snap NAME --workspace W [--folder DIR]... [--registry KEY]...
[--keep-mb N]`, `viwo changes diff NAME --workspace W`, `viwo changes list --workspace W` (doc
12.4); `POST /api/changes {action: snap|diff|list, name, folders, registry, keepMb?}` on the
active workspace; RUNTIME > WHAT CHANGED.

## 6.10 From words to the instruction

The last step between "the connection limit" and the bytes that hold it (`viwo/core/refs.py`,
`refs_code.py`, `refs_image.py`). Content search (6.7) finds the words; this finds the code that
uses them and the constants beside that code. One executable, only read.

| Step | What happens |
|------|--------------|
| IMAGE | the file's layout: which bytes load at which address and which are code. PE (x64, x86, ARM) and little-endian ELF (32/64-bit) are read; an x64 PE also gives its functions' bounds (the exception table). Any other file answers `invalid_request` |
| STRINGS | every string holding the words, any case, as UTF-8 and UTF-16LE (at most 20 occurrences, said beyond). Code refers to a string's first byte, so each occurrence is tried from the start of the plain-ASCII run before it, from the start of the run of any characters before it, and from the words themselves. `--at OFFSET` starts from a file offset instead (a search hit, a global) |
| REFERENCES | every place that addresses the target: the address stored as a pointer (4 or 8 bytes), an x64 RIP-relative displacement (found by exact arithmetic over the code, not by disassembling it all), in a 64-bit file also the address's lower 4 bytes inside code (kept only when the instruction there is read and points at it). A pointer found in data is followed once: the code that reads that pointer is listed too (`via`). At most 50 per target, said beyond |
| INSTRUCTION | capstone (BSD, the pinned Python package of `patch.bytes`) reads the instruction at each code reference: from the function's start when the file lists its functions, else from up to 192 bytes before it. A place where no instruction read points at the target is listed as `unread` (data inside code, or a chance match) |
| CONSTANTS | the constants (immediates) of the instructions within `--window` (default 40) each side, jump and call targets left out, nearest first: offset, size, value, the instruction, and a **patch set entry** (`file`, `offset`, `original`; doc 18.8). `--value N` keeps only the constants equal to N (without it the nearest 12 per reference, the rest counted). `--to M` fills in `patched`, or says why M does not fit: a one-byte constant the CPU widens with its sign holds -128..127 |
| SIGNATURE | for the first 12 constants, the unique AOB pattern from the instruction's first byte (`patch.sig`), so the entry survives the next version |

Never silent: ARM code is not read (pointers only, said); without capstone references are still
found and listed without their instructions (said, with the install hint); a file that lists no
functions is said; strings nothing refers to by address are listed with the reason (reached by
an index or an offset, as a Qt meta-object's names, or put together at run time); every cap
reached is said. The report is saved as `<workspace>/.search/<stamp>-refs.json`.

Surfaces: `viwo refs FILE (--text S | --at OFFSET) [--value N] [--to M] [--window N]
[--workspace W]` (doc 12.4); `POST /api/refs {target, file?, text | at, value?, to?, window?}`
on the active workspace; SEARCH > WHO USES IT on every hit.
