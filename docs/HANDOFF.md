# Handoff

State at **v1.23** (2026-11-19), branch `makeover` (`main` is at v1.20.27 and takes `makeover` after a
`--full` commit). What changed is in [CHANGELOG.md](../CHANGELOG.md), the design in
[docs/contract/](contract/README.md), what is implemented in
[CONFORMANCE.md](contract/CONFORMANCE.md). This page says how to work and what is open.

## Where things are

| What | Where |
|------|-------|
| rules for agents and contributors | `CLAUDE.md`, `CONTRIBUTING.md` |
| module map | `ARCHITECTURE.md` |
| design and conformance | `docs/contract/` |
| web UI, plugin add-ons, per-game indexes | `docs/ui.md`, `docs/plugins.md`, `docs/indexes.md` |
| manual checks, real-game list, CTF flags | `sqc/` (`00-README.md`, `games.md`, `ctf.json`) |
| pins | `viwo/data/tools.json`, `viwo/data/locks/` |

## How to work

```powershell
py -3.10 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e ".[unity,sevenzip,renpy,lz4,dev]"
python tools/version.py commit -m "..." [--feature|--major] [--full] [--push]
```

- **Commit** only through `tools/version.py commit`: format, lint, caps, the tests the change
  reaches (`tools/affected.py`), version bump, commit, tag. `--full` runs the whole suite:
  use it before a merge to `main` or a tag. One change per commit, subject under 72
  characters, no model names.
- **After changing** plugins or slots: `viwo config generate`. A tool pin: `python
  tools/notices.py`. A Python pin: `python tools/pin_python.py`.
- **Real tools:** `VIWO_L5=1 python -m unittest tests.test_l5_tools tests.test_l5_data
  tests.test_thirdparty` after `viwo install --all`.
- **CI** runs only on `vN.0.0` tags or by the owner's hand. Never dispatch it.

### Real games

Never from a tree being edited. Use a worktree at a committed version with its own venv
(`git worktree add ..\viwo-pass <tag>`), and keep a memory watchdog on the run.

| Run | Command (from the worktree) | Output |
|-----|-----------------------------|--------|
| free test games | `python tools/integration_games.py` | `viwo-data/integration/` |
| installed games, flags of `sqc/ctf.json` | `tools\games_pass.ps1 -Source <games folder> [-Only <folder>]` | `viwo-data/games-pass/<slug>/` |
| every capability on one game | `python tools/deep_pass.py <game> [--arms static,patching] [--workspace WS] [--dynamic]` | `viwo-data/deep-pass/<slug>/` |
| the same on an installed game's copy | `tools\games_pass.ps1 -Deep static,patching -Only <folder>` | `viwo-data/deep-pass/<slug>/` |

The presentation tools (`tools/presentation/`: `frames.py`, `deck.py`, `tech_pdf.py`,
`video.py`) are run only when the owner asks for a new deck, PDF or video.

## How a run behaves

- **Parallel:** the stages share one worker count, 80 % of the processors (`VIWO_WORKERS`);
  results keep the items' order (doc 3.1).
- **Memory:** ViWo's process runs under `[startup] memory_limit` (default 50 % of the machine).
  Child tools that keep what they convert run under a cap held out of a budget of the same
  size (`ctx.memory`). WolvenKit's runs are sized from the files' sizes (doc 8). On the
  Cyberpunk demo subset (183,515 files) the extraction takes 1 h 14 min; the budget is the
  limit there (about five WolvenKit at once).
- **Console:** every stage says what it does, counts, and how long it took; a child tool's
  lines are relayed live; `--json` keeps stdout clean.
- **Speed (profiled 2026-12-02 in two rounds, each operation measured on the old and the new
  code back to back on this machine; a sampler for every thread, a deterministic profiler for
  the main one):** a command starts in about 0.4 s (Python 0.09 s, ViWo's imports 0.3 s: the 33
  plugin packages are most of it). Round one (1.45.0 to 1.45.1): `viwo slots` and `viwo diag`
  with the tools named in `[tools]` 18.9 s to 2.1 s; a text search over the 4,100 extracted
  files of Freedoom 12.5 s to 2.2 s; carving a 1 GiB file about 18 s to 3.5 s, with
  `GET /api/jobs` answering in 61 ms at worst meanwhile (3,450 ms); `viwo profile` for 3 s on
  a running game 3.6 s (before: minutes); `GET /api/status` on a workspace of 4,100 files
  310 ms to 20 ms; each HTTP request behind this machine's system proxy 15.6 s less. Round two
  (1.45.1 to 1.45.2, antivirus off): extracting Freedoom (59 MB, 6,679 lumps, 4,100 files)
  37.3 s to 13.1 s with the same files and provenance, byte for byte; its repack 16.2 s to
  2.1 s; `viwo unpack` of one WAD 13.1 s to 5.3 s; the extract-and-clean runbook 39.2 s to
  17.6 s. The web UI loads 72 files (513 KB) in 142 ms in Edge and is usable when the
  preflight answers. Memory: 33 MB for a simple command, 84 MB at the peak of that
  extraction, 135 MB for its repack.
  What the 13 s of that extraction are now: 6,669 files created and 4,090 renamed, about
  0.3 ms and 1 ms each on this NTFS volume, done by one writer (done at once they are slower:
  measured). An antivirus adds its first read of every new file on top; `av_exclusions` removes
  that when ViWo runs elevated.
  Still open: a unique AOB signature reads its whole file several times
  (`patch_tools.signature`; `--signatures 0` skips it); other plugins' writers still make a
  folder and look a name up per file, as the Doom reader did (their fixtures are too small to
  measure); `viwo trace` and `viwo record` were not profiled (Frida and the sound package are
  not installed for Python 3.10 here).

## Gotchas

- Bash heredocs on the owner's machine halve backslashes: write files with the file tools.
- Windows Defender quarantines GodotPckTool 2.3 (allow `third_party/godotpcktool`) and holds
  loader DLLs of online-fix builds, which ViWo names as unreadable. Its exclusions need an
  elevated ViWo.
- Ghidra 12.2 needs JDK 25 and refuses project paths with a dot folder (projects live in
  `<workspace>.ghidra/`).
- qrenderdoc's first-run modal blocks `--py`; ViWo pre-answers it.
- angr is pinned at 9.2.223 (angr 10's solver crashes on Windows). Some Python pins have no
  wheel for every CPython (py7zr on 3.14, soundcard/numpy on 3.11, angr outside 3.12-3.13).
- UnityPy holds file handles until `gc.collect()`; close every handle before moving files.
- A reader given a layout that does not fit can ask for all the memory in seconds (it took
  the owner's PC down twice): keep the memory ceiling on when reproducing such a run.
- A WolvenKit run cannot start under about 1.5 GB, and drops bytes appended past a
  resource's own size when it packs.
- Owner's machine: the rejected Cheat Engine 7.7 installer left an uninstall entry and the
  `.CT` association; removing them needs one elevated command.

## Open work

**Waiting on the owner**
- Rename the repository to `ViWo` in GitHub's settings; then update `origin`,
  `viwo/core/diag.py` `REPO`, `tests/test_diag.py`, `indexes/README.md` and the URLs in
  `pyproject.toml` and the README.
- Create the `vidya_wormhole_indexes` repository; the history of `indexes/` is split off
  with `git subtree split -P indexes -b indexes-main` (`docs/indexes.md`). Then its first release, and QuickBMS scripts pinned by checksum.
- The `v2.0.0` tag: it starts the paid CI and the release.

**Needs a person at the machine**
- The game loading a change is proven on Ren'Py, Unity, RPG Maker MV, KiriKiri, Unreal, Age of Empires and Doom (SQC-RT-LOAD,
  `tools\game_shot.ps1`, `sqc/proof/`); the other engines are open.
- `viwo attach` (x64dbg live patch, Cheat Engine) and `viwo hook` on a running game
  (SQC-DYN-01, -02, -07).
- The SQC checks that need eyes and a browser (`sqc/`, results marked NOT RUN).

- Godot (the test games carry no PCK data), Bethesda, RPG Maker with a packed archive,
  QuickBMS on a real archive, Overwatch (the independent operator's).

**Linux (WSL Ubuntu-22.04, Python 3.10.12, ran at 1.30.x)**
The suite runs: `Ran 826 tests in 148 modules; FAILED: test_hook, test_owmdl, test_thirdparty` (`test_owmdl` was fixed at 1.31.1 and Pillow declared at 1.35; not rerun since),
with Pillow + UnityPy installed (without them ~26 modules fail for want of those deps). What is
left, by cause:
- `test_hook`, `test_thirdparty` (`test_python_pins...`): the 3.10 locks were written at 1.37 for
  Windows and Linux (the dev venv is 3.10 since), all but two pins whose versions publish no 3.10
  wheels: `soundcard` (its numpy 2.5.4 needs 3.11+) and `angr` 9.2.223. Not rerun on Linux since.
- `test_thirdparty` (`...ships_in_the_wheel`): the dev venv needs the `wheel` package
  (`bdist_wheel`); not a ViWo bug.
- The memory ceiling, the child cap and `memory_room` have a Linux side still only unit-tested.

**Open in the code**
- Patcher / isolation (doc 11.8, rung T4): all three tiers and programs inside a guest are
  built. VirtualBox T1 (`vbox.py`, `vbox_session.py`: a copy of the image, the VM's gdb stub and
  its console for physical memory, live snapshots, UEFI + vTPM 2.0, shared folder) and QEMU T2
  (`qemu.py`, `qemu_media.py`, `qemu_session.py`, `share.py`: overlay, installer .iso, UEFI,
  shared folder as a read-only CD, physical-memory mode) run for real
  (`VIWO_L5=1 python -m unittest tests.test_isolation_real tests.test_isolation_real_vbox
  tests.test_isolation_real_media`: boot-sector and long-mode guests). `locate` (`guest.py`,
  Volatility 3 worker with the `viwo_guest` plugin), the process view (`paging.py`), per-module
  bases and `dump --program` are proven on fakes and on a real dump of a guest with no OS.
  Cold patching inside the guest (`coldguest.py`: VirtualBox `guestcontrol`, QEMU guest agent
  `qga.py`), rollback when a program exits once patched and the patch options (`patching.py`)
  are unit-tested. **Open:** a real guest OS. The Windows 11 Enterprise evaluation ISO and the
  build script are in `C:\Users\weel-\ViWo-guests\` (outside the repo; `build-win11-guest.ps1`
  runs VirtualBox's own unattended install: UEFI, vTPM 2.0, Guest Additions, account viwo); then
  a real program located, patched live and cold, dumped, on that guest. Linux guests need a
  Volatility symbol table of their exact kernel in `third_party/volatility3/cache/symbols/`;
  ViWo does not build one yet. T3 LibVMI (`vmi.py`, `data/workers/libvmi_io.py`) waits for a
  bare-metal Linux Xen/KVMi host: the owner left it for later (a bootable stick; ask first; the
  KVMi init-data constant is from LibVMI's header and unverified). No QEMU virtual TPM or 3D on
  Windows (no swtpm, no virgl); ViWo does not use WSL (owner).
- Desktop-app frameworks (doc 13.8): the Qt embedded-resource carve recovers textual resources
  by content, not the resource tree's names (a stripped binary keeps none) — reconstructing the
  `qt_resource_struct`/`qt_resource_name` tables from a binary would give real paths. A .NET
  managed resource whose edited size changed is refused; rewriting the ManifestResource offsets,
  the CLI header size and the section table would lift that. PyInstaller PYZ-interior modules are
  read but not repacked. No Python class decompiler is pinned (bytecode only). Free
  Download Manager's connection cap is native (the `MaxConnectionsPerServerLimit` setting), so
  the full proof is a `patch.bytes` binary patch located with the disassembler (not run here).
- From words to the instruction (doc 6.10): tests on hand-built PE/ELF files, and run on Free
  Download Manager's `fdm.exe` (a registry-key string led to the `RegOpenKeyEx` arguments
  beside it). Its `MaxConnectionsPerServerLimit` is a Qt meta-object name: nothing refers to it
  by address, so that setting still needs the Qt route (property name to accessor), not built.
- What changed (doc 6.9) is tests-only: folders and a real registry key of the test's own;
  never yet used on a real program's setting (the Free Download Manager proof is the first).
- The workspace report (doc 6.8) and patch sets after a game update (doc 18.8 UPDATE) are
  tests-only: the report has run on fixture workspaces, the update on a PE fixture whose code
  was moved and then removed; neither on a real game or a real update.
- Content search (doc 6.7) is tests-only: not yet run on a real game folder or workspace. It
  reads one file at a time (no worker pool: the matching holds the GIL); a UTF-16 needle also
  matches at odd offsets (raw bytes, no alignment rule); no accent folding in any-case text.
- The game-folder guard (doc 3.1), with or without a game path, knows the games ViWo was given,
  Steam libraries, Epic and GOG installs and patched copies; a game ViWo was never given, from
  no store with marks, is still out of its reach. A patched copy or workspace inside a Steam
  library (`steamapps\common\<x>-patched` beside the game) is refused like any other target
  there; the server's own folders (`[server] workspace`, `merged`, `logs`, `temp`) are made at
  start without the guard.
- `memory_image` targets (doc 6.5): a full-memory minidump takes Ghidra long (a 14.6 MB dump
  of `ping.exe`: 47 min, 21,859 functions decompiled); a game's dump is far larger. Not yet
  run on a game's dump; the Linux `.mem` layout has no reader.
- Sanitizer phases 2-3 (doc 5.1) are tests only, on a stand-in ffmpeg: the transcode presets
  (libopus, libx264 of the pinned ffmpeg 6.1.1) and a real decoder through `core.convert` on a
  real workspace are to be run once; `[hooks]` (doc 9.5) ran on Windows only (`cmd /d /s /c`).
- CONFORMANCE rows: the way back of typeless BC6H DDS (no decoder) and of ETC, ASTC, PVRTC or
  Basis Godot textures (no decoder for those either) (doc 18.3; premultiplied DXT2/DXT4 and
  signed BC4/BC5 now encode, at 1.32; the BC1-BC7, `.ctex` and redscripts ways back are tests
  only: a real game pass for each is open, redscripts with the compiler installed in the copy;
  `pack.tpac` rewrote one real Bannerlord package by hand, unchanged and with a BC7 texture
  edited, but no repack run has put one in a patched copy the game then started: it may check
  the item checksum ViWo keeps but cannot compute), the one engine doc 13.7 still lists (Unreal
  asset export, a CUE4Parse wrapper), a structured runbook editor, more workbooks.
- LÖVE, XNA/FNA, AGS, Defold, Unreal `.locres`, Wolf RPG, GameMaker and TyranoScript (first-party
  readers and their ways back): checked on real data from the engines' own releases (CLIB 30
  templates, a Defold index-6 example bundle, the official `love.exe` fused with a test zip,
  MonoGame's test XNB files), never on a game install, and no game has run with a change. Wolf RPG
  (DXArchive v6), XNB LZX, GameMaker (the `FORM` container, at 1.33) and TyranoScript (loose
  HTML5/JS, at 1.33) are proven only on fixtures the tests write byte by byte, never on a real
  file. Defold's XTEA-CTR resource decryption (at 1.33) matches the engine's own test vector but
  has not been re-run against the real example's two encrypted resources (operator's job).
  Unverified on real data: LZ4 XNB, CLIB 6 to 21, Defold index 4 and 5 and its encrypted
  resources, any `.locres`, any Wolf RPG archive, any LZX XNB, any GameMaker or TyranoScript game.
  Open in them: XNB content other than Texture2D/SoundEffect, Wolf RPG's DXA-compressed members
  (ViWo's DXA decoder is unverified) and versions other than 6, a Defold bundle whose only
  encrypted resources are uncompressed (the key cannot be self-verified), GameMaker's full
  re-chunk (only same-size edits go back), new keys in version 3 `.locres`.
- Android packages (doc 13.9, static arm only by the owner's scope: no device, emulator or
  adb): the `android` plugin is **tests only for games** — APK, bundle, OBB, binary XML and
  `resources.arsc` fixtures written byte by byte from the AOSP format description, never a real
  game APK (one tool APK, RenderDoc's `renderdoccmd`, was extracted). Proven beyond the tests: one rebuilt fixture APK signed by the
  pinned `uber-apk-signer` 1.3.0 on the pinned JDK and verified by it (v1/v2/v3, zipalign); while
  signing, apksigner read the re-encoded binary manifest; one real non-game APK (RenderDoc 1.47's
  `renderdoccmd` arm64 APK, from the pinned RenderDoc) extracted with its manifest decoded, its two
  `.so` listed as `native_binary` targets and `librenderdoccmd.so` analysed by the pinned Ghidra
  headless (387 functions). Unverified: a real APK's manifest and
  `resources.arsc` (obfuscated names, non-standard chunks, very large tables), an `.apkm` (zip encryption is
  `needs_key`; an encryption of its own would come out as opaque members, not recognised), a real
  Unity/Unreal/Godot APK through the wrapper re-detection, the user-keystore path with a real
  keystore and the real signer (proven with a fake signer: keystore and alias from the ini, the
  passwords given for the run), installing a rebuilt APK on a device (not ViWo's job). The
  code goes to Java source through jadx 1.5.7 (`analysis.jvm`, doc 6.2): run for real on one
  tool APK (RenderDoc's `renderdoccmd`, as the package and as the `dex/` group of its
  extraction; 2 and 1 classes), on a two-class jar built by the pinned JDK and on a real library
  jar with jadx errors (said partial); not yet on a game's APK, a multi-dex app, an obfuscated
  one or a large one (time and memory: jadx gets 70 % of the machine's memory as its launcher
  sets). A workspace's `dex/` group holds every extracted APK's dex side by side, so two apps in
  one workspace come out as one target. Open: edits inside a bundle's APK have no way
  back (nested container, doc 18.3); an engine exported from an APK is not exported again from
  its OBB (one export per engine per run, doc 3.1); a packed `.apk` in a game folder offers no
  analysis target until it is extracted (Cpp2IL could read an APK itself; not wired).
  Android IL2CPP analysis (doc 6.1, `plugins/unity/apk.py`): **unverified on a real IL2CPP APK**
  (none on this machine, none downloaded). Proven: fixtures in `tests/test_android_il2cpp.py`,
  and the pinned Cpp2IL taking ViWo's force-option command line on fixture files (it got past
  argument and version handling and failed on the fake metadata, as it must). To verify: extract
  a Unity IL2CPP APK, `viwo analyze <workspace> --list` (one `il2cpp-<abi>` per ABI), run one and
  check the stub assemblies; check the Unity version read from the data headers against the
  game's.
- `hook.overlay`: neither candidate fits the rules (doc 11.7).
- Coverage: 98.2 % line / 95.0 % branch overall at 1.20.58 (`coverage run -m unittest discover
  -s tests -t .`, then `combine` and `json`). Many files are still under the per-file target of
  98 / 95. The furthest are `os/linux.py`, `contracts/paths.py` (links need rights Windows does
  not give), the isolation arm (`core/isolation/*`: QEMU/VBox/gdb need the VMs) and the packers'
  error paths. Raised to 100 % line / 100 % branch (a single Windows L0-L4 run): `core/hooks.py`,
  `plugins/dotnet/pe.py`, `plugins/qt/{qm,binres,pack,rcc}.py`, `plugins/chromium/pack.py` (their
  bad-magic, overrun, unknown-member and verify-mismatch paths; `tests/test_job_hooks.py`,
  `test_dotnet.py`, `test_qt.py`, `test_chromium.py`). Still open and high-value next:
  `plugins/dotnet/{meta,resources}.py` (need no-tables / linked-resource metadata fixtures),
  `plugins/qt/__init__.py`, `plugins/dotnet/pack.py`.
- Completeness (doc 16.0c): everything out of every game, decoded, on all three arms. Notes
  kept for it: Unity IL2CPP MonoBehaviour fields come out for the scripts whose rebuilt
  layout fits (the rest are listed without fields); Unreal models are UEFormat (glTF needs
  another exporter); a REDengine TweakDB reader was prototyped and not shipped (one game);
  Total War schemas install with `viwo install rpfm-schema-<game>`. Models as `.glb`: Total
  War rigid models versions 1, 3 (Rome II's few oldest files) and 8 (Warhammer III) are
  refused, as are flag placements and lights (no vertex data) and Rome II's one debug capsule
  (material type 46, layout not verified); version 5 names its colour maps `.tga` (71 of 157 are
  in the packs as `.dds` under the same path, not substituted); version 7 is tests only, as is all of NIF (no
  Bethesda game at hand, the skin partition included); NiTriStrips and Fallout 4's `.bgsm`
  materials are not read yet.
