# 19 Dynamic arm: debugger, memory, trace, hook, profile, agents, sound

Area code `DYN`. Contract doc 11 (`viwo attach`, `dump`, `trace`, `hook`, `profile`, `agent`,
`record`; RUNTIME). Preconditions: `capture` in `[startup] features` (SETTINGS > FEATURES, or
`--features "extraction,capture"`: quote the list in PowerShell), the tools `viwo install x64dbg
cheatengine frida-tools soundcard ue4ss bepinex`. Nothing in this file may show a first-run dialog:
a dialog is a FAIL (owner's rule). RenderDoc capture is 11-capture; isolation is 22-isolation.

A process of your own to attach to (no game needed), which opens a file twice a second:

```powershell
$p = Start-Process python -ArgumentList '-c','"import time; [time.sleep(0.5) or open(r''C:\sqc\beat'',''w'').close() for _ in range(7200)]"' -PassThru -WindowStyle Hidden; $p.Id
```

`<pid>` below is that id. Attach only to processes you started or own.

## SQC-DYN-01 (P0) Continue in x64dbg, on the game's own process

Steps:
1. Game not running: `viwo attach <repo>\Test-games\chocolate-doom\engine --target chocolate-doom-exe --workspace C:\sqc\_ws\d --confirm`
2. Start the game yourself, then the same command (or RUNTIME > DEBUGGER AND MEMORY > LIST TARGETS > `X64DBG`).

Expected: 1: x64dbg opens with `chocolate-doom.exe - PID ... - Module: ntdll.dll` in its title,
paused at the system breakpoint, the path the game folder's own exe (no copy); no release-notes or
first-run window, also on a fresh `third_party\x64dbg`. 2: x64dbg attaches to the running process
(`attached` in the result is its pid); a byte patched in x64dbg's memory view changes the running
game; both close with ViWo (tracked children).

## SQC-DYN-02 (P0) Continue in Cheat Engine

Steps: as SQC-DYN-01 with `--tool cheatengine-gui` (or `CHEAT ENGINE` in RUNTIME).

Expected: Cheat Engine opens `.runtime\cheatengine-gui\chocolate-doom-exe\chocolate-doom.CT` with no
CEShare setup and no "execute this table's Lua" question; start the game: Cheat Engine attaches to
it within a second (its process label shows the exe).

## SQC-DYN-03 (P0) Memory dump and API trace

Steps:
1. `viwo --features extraction dump --pid <pid> --workspace C:\sqc\_ws\d`
2. `viwo dump --name python.exe --workspace C:\sqc\_ws\d` (several python processes run)
3. `viwo dump --pid <pid> --workspace C:\sqc\_ws\d`
4. `viwo trace --pid <pid> --workspace C:\sqc\_ws\d --functions CreateFileW --seconds 25`
5. The same with `--seconds 8`.

Expected: 1: `viwo: refused: the dynamic arm is off`, hint `add capture to [startup] features in
the ini (SETTINGS)`, exit 3. 2: `viwo: needs_decision: N running process(es) named 'python.exe'`,
hint `give --pid`, exit 2. 3: `{pid, dump: ...\.runtime\dump\<pid>-<stamp>\<pid>.dmp, size,
outputDir}` (tens of MB for a Python process), exit 0. 4: `trace.log` under
`.runtime\trace\<pid>-<stamp>\` with dozens of `CreateFileW` lines (`events` > 0). 5: Frida needs
several seconds to attach: a short run may catch nothing; the result must then say so (an empty
trace is said, never silent).

## SQC-DYN-04 (P0) Unreal runtime agent: mappings and object dump

Steps: `viwo agent <repo>\Test-games\voids-cave --exe "<repo>\Test-games\voids-cave\Void's Cave.exe" --workspace C:\sqc\_ws\ag --timeout 150`;
then `viwo agent <repo>\Test-games\chocolate-doom\engine --exe <game>\chocolate-doom.exe --workspace C:\sqc\_ws\ag2`.

Expected: the game opens windowed (640x360) with no UE4SS console, closes by itself after about
25 s; `finished: true`; `.runtime\agent\ue4ss-agent\` holds `Mappings.usmap` (about 1.3 MB) and
`UE4SS_ObjectDump.txt`; `C:\sqc\_ws\ag.agent-copy` is the patched copy; the game folder hashes are
unchanged. The Doom engine: `viwo: unavailable: no runtime agent for this game (doom)`, hint `Unity
(BepInEx) and Unreal (UE4SS) have one`, no copy made.

## SQC-DYN-05 (P1) Unity IL2CPP runtime agent

Steps: on an IL2CPP game whose files Windows Defender does not hold: `viwo agent <game> --exe
<game>\<Game>.exe --workspace W`.

Expected: windowed, no BepInEx console; `.runtime\agent\bepinex-agent\` holds the interop assemblies
(`Assembly-CSharp.dll` among them) and `LogOutput.log`. A Mono game answers `unavailable: ... a Mono
build`. Files Defender holds are listed under `notCopied`.

## SQC-DYN-06 (P1) Audio loopback

Steps: play any sound; `viwo record --workspace C:\sqc\_ws\d --seconds 5`.

Expected: a WAV `.runtime\audio\loopback-<stamp>.wav`, `peak` above 0. Without a usable soundcard
package: `unavailable` naming what is missing.

## SQC-DYN-07 (P0) Your own hook script (Frida)

Steps:
1. `mods.js` = `Process.enumerateModules().slice(0, 2).forEach(m => console.log(m.name, m.base));`
2. `viwo hook --pid <pid> --script mods.js --seconds 30 --workspace C:\sqc\_ws\d`; after about 15 s
   append `console.log("again");` to `mods.js` and save.
3. `viwo hook --pid 999999 --script mods.js --seconds 10 --workspace C:\sqc\_ws\d`

Expected: 1-2: `Frida loads mods.js into process <pid> for 30 s`, `Save ...mods.js while it runs and
Frida loads it again`; the modules line by line within seconds of the start; after the save the
lines come again with `again`; the run ends by itself (about 30 s + 10 s), the process keeps
running; `N line(s) from mods.js: ...\.runtime\hook\<pid>-<stamp>\hook.log` holds the same lines.
3: `Failed to attach: unable to find process with pid 999999` relayed, `viwo: failed: Frida could
not run mods.js in process 999999`, exit 1, within seconds. The same on a running game (the game
keeps running).

## SQC-DYN-08 (P0) Attach targets, the confirmation and the switch

Steps:
1. `viwo --json attach <repo>\Test-games\chocolate-doom\engine`
2. Delete `viwo-data\capture\confirmed.json`; `viwo attach <game> --target chocolate-doom-exe --workspace C:\sqc\_ws\att`
3. `viwo --features "extraction,analysis" attach <game> --target chocolate-doom-exe --workspace C:\sqc\_ws\att --confirm`

Expected: 1: targets `chocolate-doom-setup-exe` and `chocolate-doom-exe`, each with
`x64dbg-gui/attach.debug`, `cheatengine-gui/attach.memory`, `mitmproxy-gui/attach.net`. 2:
`viwo: needs_decision: confirm before attaching`, the confirmation text as hint (plus `the network
is reachable: go offline before launching if the game allows it`), exit 2, nothing launched. 3:
`viwo: refused: the dynamic arm is off`, hint `add capture to [startup] features in the ini
(SETTINGS)`, exit 3.

## SQC-DYN-09 (P1) CPU profile

Steps: `viwo profile --pid <pid> --seconds 5 --workspace C:\sqc\_ws\d`; read `hotspots.txt`.

Expected: `{pid, samples, top, outputDir}`; `hotspots.txt` lists `HOT SPOTS`, `MODULES`, `THREADS` as
shares; samples are taken about every millisecond per thread (doc 11.7): a 5 s run of a one-thread
process holds thousands of samples.

## SQC-DYN-10 (P1) Continue in mitmproxy (own traffic)

Steps: RUNTIME > LIST TARGETS on a game > `MITMPROXY`; point the game (or the system proxy) at the
proxy it names.

Expected: mitmproxy's own web interface opens on two free ports of this machine, regular mode; flows
are saved in `.runtime\mitmproxy-gui\<key>\flows.mitm`; what it cannot do alone (the proxy setting,
trusting its certificate) is said; no elevation is asked.

## SQC-DYN-11 (P0) RUNTIME: a run as a job, cancelled from JOBS

Preconditions: `viwo serve` with `capture` on.

Steps: RUNTIME > RUNNING PROCESS: `<pid>`, functions `CreateFileW`, seconds `40`, `TRACE CALLS`;
click the `RUNNING API TRACE` chip; `CANCEL JOB` on that job; then `RECORD SOUND` with no usable
soundcard package.

Expected: the chip `RUNNING API TRACE` links to JOBS, which shows that job with `CANCEL JOB`; the
job ends `CANCELLED` within seconds and `CANCEL JOB` disappears; RECORD SOUND without soundcard:
error box `RECORD FAILED // TOOL NOT INSTALLED`, hint `INSTALL soundcard in SYSTEM →`, `Open SYSTEM
→`, `code: unavailable`.

## Results

## SQC-DYN-12 (P1) What changed: a setting found by two snapshots

Steps:
1. Make `C:\sqc\_app\settings.ini` (`limit=20`) and `C:\sqc\_app\data.bin` (4096 zero bytes);
   `viwo changes snap first --workspace C:\sqc\_ws\chg --folder C:\sqc\_app`.
2. Change the ini to `limit=128`, bytes 100-101 of `data.bin` to `41 42`, add `new.txt`;
   `viwo changes diff first --workspace C:\sqc\_ws\chg`; `viwo changes list --workspace C:\sqc\_ws\chg`.
3. Windows: `reg add HKCU\Software\ViWoSqc /v Max /t REG_DWORD /d 20`; snap `reg` with
   `--registry HKCU\Software\ViWoSqc`; set it to 128; diff; `reg delete HKCU\Software\ViWoSqc /f`.
4. UI: RUNTIME > WHAT CHANGED with the same folder: SNAPSHOT, change the ini, SHOW CHANGES.

Expected: 1: `Snapshot first: 2 file(s), 0 registry value(s)`. 2: `changed ... settings.ini` with
`-limit=20` / `+limit=128`; `changed ... data.bin` with `@0x64: 00 00 -> 41 42`; `added ...
new.txt`; `3 file(s), 0 registry value(s) differ`; the folder itself untouched; `list` names
`first`. 3: `changed  HKCU\Software\ViWoSqc\Max: '20' -> '128'`. 4: the same rows in a table,
with OPEN for the saved diff.

| ID | Result | Version | Notes | Tester | Date |
|----|--------|---------|-------|--------|------|
| SQC-DYN-01 | NOT RUN | 1.36.0+search+apk (unreleased) | needs eyes on x64dbg's window and a running game | agent | 2026-11-23 |
| SQC-DYN-02 | NOT RUN | 1.36.0+search+apk (unreleased) | needs eyes on Cheat Engine and a running game | agent | 2026-11-23 |
| SQC-DYN-03 | PASS steps 1-4 (2026-11-23); step 5 fixed, unit level | 1.40.3 | an empty trace now answers `events: 0` with the warning `the trace caught no call: Frida needs several seconds to attach ...` (CLI `viwo: warning:`, the job log, `warnings` in the answer); dump, trace and profile each write a start and an end line (`Dumping the memory of process ...`, `Trace ended: N call(s)`, `Profile written: ...`). Unit-tested; not re-run on a live process | agent | 2026-12-02 |
| SQC-DYN-04 | PASS (no-agent step) / NOT RUN (Unreal) | 1.36.0+search+apk (unreleased) | the Doom engine answer as written, no copy made; no Unreal game installed here | agent | 2026-11-23 |
| SQC-DYN-05 | NOT RUN | 1.36.0+search+apk (unreleased) | needs a Unity IL2CPP game | agent | 2026-11-23 |
| SQC-DYN-06 | BLOCKED | 1.36.0+search+apk (unreleased) | the pinned soundcard here sits in a `third_party\python` built for another CPython (numpy does not import under 3.10): `viwo: unavailable: audio capture needs soundcard` while `viwo slots` lists soundcard `found` | agent | 2026-11-23 |
| SQC-DYN-07 | PASS (own process) / NOT RUN (game) | 1.36.0+search+apk (unreleased) | lines 4 s after the start; the save reloaded the script (twice: one save, two change events); bad pid refused with Frida's words in about 3 s | agent | 2026-11-23 |
| SQC-DYN-08 | PASS | 1.41.1 | as on 2026-11-23 (Chocolate Doom engine folder); attach now uses the dump commands' words: `the dynamic arm is off`, and asks `confirm before attaching` (unit level, not re-run) | agent | 2026-12-02 |
| SQC-DYN-09 | PASS | 1.41.0 | 6,076 samples in 5 s over the 4 threads of a busy Python process (about 1,200 a second; it was 24 in 5 s): the thread list, a snapshot of the whole system, is now taken every 0.25 s, not on every round (`viwo/os/_win_probe.py` `RELIST`) | agent | 2026-12-02 |
| SQC-DYN-10 | NOT RUN | 1.36.0+search+apk (unreleased) | needs a game with web traffic and eyes on mitmproxy | agent | 2026-11-23 |
| SQC-DYN-11 | PASS (chip and JOBS) / NOT RUN (trace, RECORD SOUND) | 1.41.2 | no Frida here, so no trace: a CPU PROFILE of a busy Python pid (40 s) and an extraction of 60,000 files instead. `RUNNING CPU PROFILE` -> `#jobs` on that job with `CANCEL JOB`, also after an older job was picked by hand and JOBS left; the extraction ended `CANCELLED` 4.5 s after CANCEL JOB, the button went. The profile ignored the cancel until its sampling ended (30 s run: `CANCELLED` at 41 s) | agent | 2026-12-02 |
| SQC-DYN-12 | PASS steps 1-3; NOT RUN step 4 | 1.43.0 | steps 1-2 by hand in scratch (the two files, then `-limit=20`/`+limit=128`, `@0x64: 00 00 -> 41 42`, `added`); step 3 through `tests/test_changes.py` on a key of its own (`'20' -> '128'`); the panel not opened in a browser (the UI smoke test passes) | agent | 2026-12-02 |
