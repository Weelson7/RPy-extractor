# 22 Isolation sessions (`viwo isolate`, `/api/runtime/isolation`, RUNTIME)

Area code `ISO`. Contract doc 11.8 (`viwo/core/isolation/`: `session.py`, `live.py`,
`patching.py`, `guest.py`, `paging.py`, `coldguest.py`, `qemu.py`, `qemu_media.py`,
`qemu_session.py`, `qmp.py`, `gdb.py`, `qga.py`, `share.py`, `vbox.py`, `vbox_session.py`,
`vmi.py`; `viwo/cli_isolate.py`; `viwo/api/handlers_isolation.py`; RUNTIME > ISOLATION PATCHER,
`viwo/web/js/views/isolation.js`). A session boots a guest behind a tier (T1 VirtualBox, T2 QEMU)
or attaches to a running one (T3 LibVMI) and leaves it running; every other action rejoins it
from the record `<ws>\.runtime\isolation\session.json`. The guest image is never written (QEMU: a
qcow2 overlay beside the session; VirtualBox: a copy of the image in the session folder). A live
patch is the cold patch set's located offset written at its address under suspend, write,
verify, resume, and journalled (`journal.jsonl`) so `undo` puts the bytes back. `locate` finds a
program inside the guest OS (Volatility 3 over a RAM dump); from then on patches go through that
process's own page tables. `deploy`/`restore` write the same set into the guest's own files.

Preconditions:
- QEMU: `viwo install qemu`, or `VIWO_QEMU` / `[tools] qemu =` pointing at your own
  `qemu-system-x86_64.exe` (`qemu-img.exe` beside it gives the kept overlay and the VirtualBox
  disk conversion).
- VirtualBox (T1 checks): VirtualBox 7.x installed (`VBoxManage` on its usual path, or
  `VIWO_VBOXMANAGE`). The T1 checks create, start and delete VMs named `viwo-<image>-<hash>`
  only: run `VBoxManage list vms` before and after and compare; no other VM may change.
- pycdlib (`viwo install pycdlib`, in `.[isolation]`) for `--share` on QEMU and the media checks.
- Volatility 3 for `locate` and `dump --program`: the first `locate` installs it by itself into
  `third_party/volatility3/` (a pinned download); install it beforehand (`viwo install
  volatility3`) where the run must not download.
- No guest operating system is needed except where a check says so. Two tiny guests stand in:
  `boot.img`, a 512-byte boot sector that spins in real mode with a marker the BIOS loads at
  `0x7C10`; `long.img`, the real-tool tests' long-mode guest (own page tables, the marker kept at
  `0x7D00` in the identity-mapped first 2 MB and copied to physical `0x9000`, a counter it keeps
  bumping). A "program" file holds the same marker at the same offset (outside a PE a patch set's
  offset is its address):

```powershell
mkdir C:\sqc\_iso\prog, C:\sqc\_iso\prog2, "C:\sqc\_iso\share\Sub Dir"
python -c "s=bytearray(512);s[0:2]=b'\xeb\xfe';s[16:36]=b'VIWO-MARK-0123456789';s[510:512]=b'\x55\xaa';open(r'C:\sqc\_iso\boot.img','wb').write(bytes(s)+bytes((1<<20)-512))"
python -c "d=bytearray(0x8000);d[0x7c10:0x7c24]=b'VIWO-MARK-0123456789';open(r'C:\sqc\_iso\prog\raw.bin','wb').write(d)"
python -c "from tests.test_isolation_real import long_mode_sector as l, MARK as m;open(r'C:\sqc\_iso\long.img','wb').write(l());d=bytearray(0x8000);d[0x7d00:0x7d14]=m;open(r'C:\sqc\_iso\prog2\raw.bin','wb').write(d)"
Set-Content -Encoding ascii C:\sqc\_iso\mark.patch.json '{"schema": 1, "title": "mark", "patches": [{"file": "raw.bin", "offset": "0x7c10", "original": "56 49 57 4F 2D 4D 41 52", "patched": "50 41 54 43 48 45 44 21"}]}'
Set-Content -Encoding ascii C:\sqc\_iso\mark2.patch.json '{"schema": 1, "title": "mark2", "patches": [{"file": "raw.bin", "offset": "0x7d00", "original": "56 49 57 4F 2D 4D 41 52", "patched": "50 41 54 43 48 45 44 21"}]}'
Set-Content -Encoding ascii "C:\sqc\_iso\share\Sub Dir\a long name past sixty-four characters for Joliet to cut.bin" GAME-DATA-0123456789
(Get-FileHash C:\sqc\_iso\boot.img).Hash > C:\sqc\_iso\boot.sha
(Get-FileHash C:\sqc\_iso\long.img).Hash > C:\sqc\_iso\long.sha
```

Pass `--tier` every time: with VirtualBox installed the default (the first ready tier by number)
is T1 VirtualBox. Pass `--headless` and a small `--memory` (64 MB is enough for these guests).
Always `viwo isolate stop` what you start, and at the end check that no `qemu-system-x86_64`,
`VBoxHeadless` or `VirtualBoxVM` process is left. Terminal 1 holds the session (`isolate start`
runs until the guest ends or Ctrl+C); the other steps run in terminal 2. "Search a dump for X"
means `viwo search <ws>\.runtime\isolation\dumps\<name>.elf --text X --quiet`.

## SQC-ISO-01 (P0) The tiers and their readiness

Steps: `viwo isolate`; `viwo --json isolate --list`.

Expected: `tiers` lists `isolation.qemu` / `qemu` (tier 2), `isolation.vbox` / `vbox` (tier 1),
`isolation.vmi` / `libvmi` (tier 3), each with `slot`, `backend`, `tier`, `requirement`,
`ready`, `wall`, `detail`. QEMU `ready: true` when found; VirtualBox ready only when `VBoxManage`
is found (requirement `VirtualBox base package (VBoxManage); a kernel driver and one-time
elevation`); on Windows (and WSL2) libvmi `ready: false`, `wall: "not_ready"`, detail `a
bare-metal Linux Xen or KVMi host with LibVMI (not available on Windows)`. Exit 0. Listing
needs no workspace and no feature switch.

## SQC-ISO-02 (P0) Requests that cannot run are refused by name

Steps:
1. `viwo isolate status`
2. `viwo isolate status --workspace C:\sqc\_ws\iso`
3. `viwo isolate frobnicate --workspace C:\sqc\_ws\iso`
4. `viwo isolate start --tier nope --image C:\sqc\_iso\boot.img --workspace C:\sqc\_ws\iso`
5. `viwo isolate start --tier libvmi --domain win11 --workspace C:\sqc\_ws\iso` (Windows)

Expected: 1: `viwo: invalid_request: give --workspace <folder>`, exit 2. 2: `viwo: not_found: no
isolation session runs in this workspace (none was started here)`, exit 1. 3: `not_found:
executable not found: frobnicate`, hint `or an action name` (anything not an action is the one-shot
form's executable), exit 1. 4: `invalid_request: no isolation tier 'nope'`, hint `vbox|qemu|libvmi`,
exit 2. 5: `unavailable: libvmi not ready: a bare-metal Linux Xen or KVMi host with LibVMI (not
available on Windows)`, exit 1.

## SQC-ISO-03 (P0) A QEMU session that holds; status, pause, resume; one session per workspace

Steps:
1. Terminal 1: `viwo isolate start --tier qemu --image C:\sqc\_iso\boot.img --workspace C:\sqc\_ws\iso --headless --memory 64 --cpus 1 --accel tcg --snapshot`
2. Terminal 2: `viwo --json isolate status --workspace C:\sqc\_ws\iso`; then `pause`, `status`, `resume`, `status`.
3. Terminal 2: the command of step 1 again.

Expected:
- 1: `QEMU disk: new overlay on the raw image; the image itself is not written`, `QEMU started on
  tcg; network closed; control on loopback`, `Isolation session is up; viwo isolate stop (or
  closing the guest) ends it`; the command keeps running; `session.json` (tier, qmp, gdb and qga
  ports, accel, pid, image) and `qemu\overlay.qcow2` appear under
  `C:\sqc\_ws\iso\.runtime\isolation\`. No window opens (headless).
- 2: `running: true`, `accel: "tcg"` (no port numbers in `status`); after `pause` `running:
  false` (also in `status`); after `resume` `running: true`.
- 3: `viwo: busy: a session already runs in this workspace`, hint `isolate stop`, exit 1.

## SQC-ISO-04 (P0) Live patch, journal, dump, undo, snapshot, rollback and the journal after it

Preconditions: the session of SQC-ISO-03 runs.

Steps (terminal 2, `--workspace C:\sqc\_ws\iso` on each):
1. `viwo --json isolate snapshot --name clean`
2. `viwo --json isolate patch --exe C:\sqc\_iso\prog\raw.bin --patchset C:\sqc\_iso\mark.patch.json`; read `.runtime\isolation\journal.jsonl`.
3. `viwo isolate dump --name p1`; search `p1.elf` for `PATCHED!K-0123`.
4. `viwo --json isolate undo`; dump `u1`; search `u1.elf` for `VIWO-MARK-0123`.
5. The patch of step 2 again; `viwo --json isolate rollback --name clean`; read the journal; dump `r1`; search `r1.elf` for `VIWO-MARK-0123`; `viwo --json isolate undo`.
6. `viwo isolate dump --name ../x`; `viwo isolate rollback --name nosuch`

Expected:
- 1: `{"tier": "qemu", "action": "snapshot", "snapshot": "clean"}`.
- 2: `written: true`, `journalled: 1`, the result `ready`, `wall: "none"`; the journal holds one
  line `{"addr": 31760, "old": "5649574f2d4d4152", "new": "5041544348454421", ..., "pid": 0,
  "dtb": 0, "mode": "phys"}` (`0x7C10`, pinned to vCPU 0's address space of that moment: paging
  off in real mode).
- 3: `p1.elf` is the guest RAM as an ELF core (84,018,259 bytes for 64 MB); 1 hit.
- 4: `restored: 1, edits: 1`, the journal file is gone; `u1.elf` holds the marker again (1 hit).
- 5: `rollback: "clean"` with `journal: {"kept": 0, "dropped": 1, "unread": 0}` and the line
  `Journal after the rollback: 1 edit(s) the snapshot took back left it; 0 stay for undo`; the
  journal file is gone; `r1.elf` holds the marker (1 hit); `undo` answers `restored: 0, edits: 0`
  (nothing of the rolled-back edit is left to report). An edit made before the snapshot stays in
  the journal (`kept`) and `undo` still puts it back.
- 6: `invalid_request: a dump name is letters, digits, _ . -` (exit 2); `failed: Error: Snapshot
  'nosuch' does not exist in one or more devices` (QEMU's words, exit 1).

## SQC-ISO-05 (P0) Stop; the image untouched; the overlay kept

Steps: `viwo --json isolate stop --workspace C:\sqc\_ws\iso`; then `status`; compare
`(Get-FileHash C:\sqc\_iso\boot.img).Hash` with `boot.sha`; list `.runtime\isolation\`.

Expected: `stopped: true`; terminal 1 ends with its JSON (`started: true`, ..., `ended: "guest"`),
exit 0; `status` answers `not_found` as in SQC-ISO-02 step 2; no `qemu-system-x86_64` process left;
the image hash unchanged; `qemu\overlay.qcow2` and `dumps\` kept; `session.json` and
`journal.jsonl` gone.

## SQC-ISO-06 (P1) Hardware acceleration and what it cannot do

Steps: terminal 1: the start of SQC-ISO-03 without `--accel tcg` and without `--snapshot`; terminal 2:
`status`; `viwo isolate snapshot --name s1 --workspace C:\sqc\_ws\iso`; `patch` as in SQC-ISO-04;
`undo`; `stop`.

Expected: `QEMU disk: disk kept from before (...overlay.qcow2)`; `QEMU started on whpx` (Windows
with the Windows Hypervisor Platform; `kvm` on Linux; else `tcg` and the reason said); `snapshot`
answers `viwo: unavailable: this accelerator cannot save state (WHPX): start the session with a
snapshot or TCG`, exit 1; the live patch is written under WHPX (`journalled: 1`); `undo`
`restored: 1`; `stop` ends terminal 1.

## SQC-ISO-07 (P1) `--fresh` and the one-shot form

Steps:
1. `viwo isolate C:\sqc\_iso\prog\raw.bin --patchset C:\sqc\_iso\mark.patch.json --tier qemu --image C:\sqc\_iso\boot.img --workspace C:\sqc\_ws\iso2 --headless --memory 64 --cpus 1 --accel tcg`
2. Terminal 1: the start of SQC-ISO-03 with `--fresh`; terminal 2: `stop`.

Expected: 1: one command starts the guest, says `Isolation session is up for this command only;
it closes by itself when done` (and nothing about `isolate stop`), writes the set (`written:
true`, result `ready`, `wall: none`) and closes it: exit 0, no QEMU process left, no
`session.json` left in `iso2`. 2: `QEMU disk: new overlay on the raw image` (the kept overlay
discarded).

## SQC-ISO-08 (P0) API: `GET` and `POST /api/runtime/isolation`

Preconditions: `viwo serve --port 8191 --no-browser`; an active workspace that is empty or made
by ViWo (`POST /api/workspace {"path": "C:\\sqc\\_ws\\api1"}`). Calls with the token (README
"API checks").

Steps:
1. `GET /api/runtime/isolation`
2. `POST {"action": "status"}`; `{"action": "start", "memory": "lots"}`; `{"action": "start", "tier": "nope", "image": "C:\\sqc\\_iso\\boot.img"}`; `{"action": "start", "tier": "libvmi", "domain": "d1"}`
3. `POST {"action": "start", "tier": "qemu", "image": "C:\\sqc\\_iso\\boot.img", "memory": 64, "cpus": 1, "headless": true, "accel": "tcg", "snapshot": true}`; `{"action": "status"}`; the same start again.
4. `{"action": "snapshot", "name": "clean"}`; `{"action": "patch", "exePath": "C:\\sqc\\_iso\\prog\\raw.bin", "patchSet": "C:\\sqc\\_iso\\mark.patch.json", "snapshot": true, "hold": 1}`; `{"action": "rollback", "name": "clean"}`; `{"action": "undo"}`; the patch without `snapshot`/`hold`; `{"action": "undo"}`
5. `{"action": "dump", "name": "a1"}`; `{"action": "dump", "program": true}`; `{"action": "deploy", "patchSet": "..."}`; `{"action": "stop"}`
6. `POST {"tier": "qemu", "image": "...", "exePath": "C:\\nope.exe"}` (no action: the one-shot form)

Expected: 1: `{success, tiers, enabled}` (the three tiers of SQC-ISO-01; `enabled` mirrors the
`capture` switch, which isolation does not need). 2: `not_found` (no session), `invalid_request`
`pid, base, memory and cpus must be numbers`, `invalid_request` `no isolation tier 'nope'` (hint
`vbox|qemu|libvmi`), `unavailable` `libvmi not ready: ...`. 3: `started: true`, `accel: "tcg"`,
the server owns the guest; `running: true`; then `busy`. 4: `snapshot: "clean"`; `written: true`,
`journalled: 1`, `snapshot: "pre-patch-<time>"`, `reverts: 0`; `rollback: "clean"`, `journal:
{"kept": 0, "dropped": 1, "unread": 0}`; `restored: 0, edits: 0`; `journalled: 1`; `restored: 1,
edits: 1`. 5: `dump` with `size` 84,018,259; `invalid_request` `locate the program first` (hint
`isolate locate NAME`); `invalid_request` `deploy needs the program's folder in the guest`;
`stopped: true`, no QEMU process left. 6: `not_found` `Executable not found`, hint `an absolute
path`. Every failure is a `[FAILED] POST /api/runtime/isolation: ...` line in the server log.

## SQC-ISO-09 (P0) RUNTIME > ISOLATION PATCHER

Preconditions: `viwo serve`; the active workspace of SQC-ISO-08 with no session.

Steps: DYNAMIC arm > RUNTIME, panel `ISOLATION PATCHER`.
1. Read the panel; `LIST TIERS`.
2. `STATUS`.
3. Empty `GUEST IMAGE` (and `DOMAIN`), `START`.
4. `GUEST IMAGE` `C:\sqc\_iso\boot.img`, leave every other field as it is and read what `START`
   would send (the browser's network panel; on a machine with VirtualBox installed do not let it
   run: it starts a VirtualBox VM of 4096 MB with a window).
5. `TIER` `T2 QEMU`, `ACCELERATOR` `TCG`, `MEMORY` 64, `CPUS` 1, `NO WINDOW` on, `SNAPSHOT` on;
   `START`; `STATUS`; `PAUSE`; `RESUME`; `SNAPSHOT`.
6. The program `C:\sqc\_iso\prog\raw.bin`, the set `C:\sqc\_iso\mark.patch.json`, `HOLD` 1;
   `PATCH`; `ROLLBACK`; `UNDO`; `PATCH`; `UNDO`; `DUMP RAM`; `DUMP PROGRAM`; `PATCH GUEST FILES`
   (no guest folder); `STOP`.
7. `SNAPSHOT` off, `START`, `SNAPSHOT`, `PATCH`, `ROLLBACK`, `UNDO`, `STOP`.

Expected:
- 1: badge `COLD + LIVE`; the note (image never written, no network unless asked, LOCATE finds
  the program inside the guest, the same patch set written live and journalled, UNDO puts every
  byte back, a tier that cannot run says what it needs); labels `GUEST IMAGE (DISK, OR AN
  INSTALLER .ISO)`, `TIER`, `ACCELERATOR (QEMU)`, `MEMORY (MB)`, `CPUS`, `DOMAIN (T3 ATTACHES TO A
  RUNNING ONE)`, `SHARED FOLDER (READ-ONLY IN THE GUEST)`, `NAME`, `PROGRAM IN THE GUEST`, `PATCH
  SET AND THE PROGRAM IT IS LOCATED IN`, `WAIT FOR PAGES (S)`, `HOLD AGAINST REVERTS (S)`, `COLD,
  INSIDE THE GUEST: ...`; switches `NETWORK`, `NO WINDOW`, `UEFI + TPM`, `3D`, `SNAPSHOT`, `FRESH
  DISK`, all off; `TIER` offers first ready / T1 VirtualBox / T2 QEMU / T3 DRAKVUF/LibVMI; buttons
  `LIST TIERS`, `START STATUS PAUSE RESUME SNAPSHOT ROLLBACK STOP`, `LOCATE`, `DUMP RAM`, `DUMP
  PROGRAM`, `PATCH`, `UNDO`, `PATCH GUEST FILES`, `RESTORE GUEST FILES`. The table: `T2 qemu READY
  —`, `T1 vbox READY —` (VirtualBox installed), `T3 libvmi NOT READY a bare-metal Linux Xen or KVMi
  host with LibVMI (not available on Windows)`.
- 2: error box `STATUS FAILED // NOT FOUND`, `no isolation session runs in this workspace (none
  was started here)`, `code: not_found`.
- 3: toast `NOTE Cannot start: enter the guest image (or a T3 domain).`; no request is sent.
- 4: the body carries every field: `tier: ""` (first ready), `accel: ""`, `memory: 4096`,
  `cpus: 2`, `headless: false`, `snapshot: false`, the other switches `false` (the CLI's
  defaults).
- 5: the body carries `tier: "qemu"`, `accel: "tcg"`, `memory: 64`, `cpus: 1`, `headless: true`,
  `snapshot: true`; the panel's key/values follow each action (`STARTED true`, `TIER qemu`, `ACCEL
  tcg`...; `RUNNING true/false/true`; `SNAPSHOT base`).
- 6: `PATCH`: `SNAPSHOT pre-patch-<time>`, `WRITTEN true`, `JOURNALLED 1`, `REVERTS 0`, `31760
  ready · written`; `ROLLBACK base`; `UNDO` `RESTORED 0 EDITS 0`; `PATCH` again then `UNDO`
  `RESTORED 1 EDITS 1`; `DUMP RAM` `DUMP ...\dumps\guest-<time>.elf SIZE 84018259`; `DUMP PROGRAM`
  error box `... // CHECK YOUR INPUT locate the program first`, hint `isolate locate NAME`; `PATCH
  GUEST FILES` toast `NOTE Cannot deploy: enter the program's folder inside the guest.`;
  `STOPPED true`.
- 7: `ROLLBACK` shows `JOURNAL 1 taken back by the snapshot · 0 kept for UNDO`; `UNDO` `RESTORED 0
  EDITS 0`.

## SQC-ISO-10 (P0) A VirtualBox session: lifecycle, patch, journal, dump, rollback, stop

Preconditions: VirtualBox installed; `VBoxManage list vms` noted.

Steps (workspace `C:\sqc\_ws\vbox`):
1. Terminal 1: `viwo isolate start --tier vbox --image C:\sqc\_iso\long.img --workspace C:\sqc\_ws\vbox --headless --memory 64 --cpus 1`
2. Terminal 2: `status`; `pause`; `resume`; `snapshot --name clean`.
3. `patch --exe C:\sqc\_iso\prog2\raw.bin --patchset C:\sqc\_iso\mark2.patch.json`; read the journal; dump `p1`, search it for `PATCHED!K-0123`; `undo`; dump `u1`, search it for `VIWO-MARK-0123`.
4. The patch again; `rollback --name clean`; `status`; `VBoxManage list runningvms`. Then
   `rollback --name clean` once more and, while it runs, `status` from a third terminal;
   `rollback --name nosuch`.
5. `stop` (when the session still answers); `VBoxManage list vms`; compare the image hash with
   `long.sha`; list `.runtime\isolation\vbox\`.
6. Terminal 1 again with `boot.img` (real mode) in workspace `C:\sqc\_ws\vbox0`; `patch --exe
   C:\sqc\_iso\prog\raw.bin --patchset C:\sqc\_iso\mark.patch.json`; `stop`.
7. Terminal 1 as in step 1; `stop`; again with `--fresh`; `stop`.

Expected:
- 1: `VirtualBox: copying long.img (1 MB) into ...; it is never written`, `VirtualBox VM
  viwo-long-<hash> started; network closed; gdb stub on loopback`, `Isolation session is up; ...`.
- 2: `running: true`, `vm: "viwo-long-<hash>"`, `type: "headless"`; `running: false`; `running:
  true`; `snapshot: "clean"` (a live snapshot).
- 3: `written: true`, `journalled: 1`; the journal line has `"dtb": 4096, "mode": "x64"` (the
  vCPU's own CR3); `p1.elf` (about 80 MB, the VM's core) has 1 hit; `restored: 1, edits: 1`;
  `u1.elf` holds the marker.
- 4: `rollback: "clean"` (VirtualBox powers off, restores, starts again) with the journal line of
  SQC-ISO-04; terminal 1 keeps holding the session; `status` answers `running: true`. The
  `status` during the second rollback answers `busy: the session's guest is in a rollback by
  another call` (hint `try again when it is done`) while the VM is off, `running: true` once it
  is back; `session.json` stays. `nosuch`: `failed: no snapshot 'nosuch' of viwo-long-<hash>`,
  exit 1, and the VM keeps running.
- 5: `stopped: true` (no `warning`); terminal 1 ends with `ended: "guest"`, exit 0, no
  traceback; the VM is no longer registered (`list vms` as before the
  check); image hash unchanged; the VM folder (`viwo-long-<hash>\`, its disk and snapshots) kept.
- 6: the patch is written in real mode as on QEMU (`written: true`, `journalled: 1`).
- 7: `VirtualBox: the VM kept from before (...)`; with `--fresh` `VirtualBox: the earlier VM of
  this workspace is discarded (...)` and a new copy is made.

## SQC-ISO-11 (P1) What a guest boots from: installer .iso, UEFI, vTPM, a read-only shared folder

Steps:
1. Terminal 1: `viwo isolate start --tier qemu --image C:\sqc\_iso\boot.img --workspace C:\sqc\_ws\iso3 --headless --memory 256 --cpus 1 --accel tcg --efi --share C:\sqc\_iso\share --gpu`
2. Terminal 2: QEMU's `query-block` over the session's QMP port (`session.json` `qmp`); list
   `.runtime\isolation\qemu\`; read the share's file from `share.iso` by its full UDF name
   (pycdlib); `stop`.
3. `VIWO_L5=1 python -m unittest tests.test_isolation_real_media` (QEMU: UEFI, an installer .iso
   with a new disk, the share; VirtualBox: UEFI + TPM 2.0, the installer on the DVD beside a new
   disk, the shared folder, 3D), with `VIWO_QEMU` set and VirtualBox installed.

Expected:
- 1: `QEMU: no 3D acceleration on this host (no virgl on Windows); 3D: the vbox tier` (warn),
  `QEMU: UEFI; no virtual TPM on this QEMU (a guest that insists on one: the vbox tier)` (warn),
  `Share: writing ...share (1 files, 0 MB) as ...`, `QEMU started on tcg`.
- 2: drives `ide0-hd0` the overlay, `pflash0` QEMU's `edk2-x86_64-code.fd` read-only, `pflash1`
  the session's `efi-vars.fd`, `ide0-cd1` `share.iso` read-only; `efi-vars.fd`, `overlay.qcow2`,
  `share.iso`, `share.json` in the folder; the UDF read gives `GAME-DATA-0123456789`.
- 3: both tests `ok`; `VBoxManage list vms` unchanged afterwards.

## SQC-ISO-12 (P0) `locate`: a program inside the guest

Steps:
1. On the QEMU session of SQC-ISO-03 (no OS in the guest): `viwo --json isolate locate --workspace C:\sqc\_ws\iso`.
2. With a real guest OS (Windows or Linux) booted under a tier: `locate` (no name: the process
   list); `locate --process <program>`; `status`; `patch --exe <the program's file on the host>
   --patchset <set>` without `--base`; `undo`; restart the program in the guest, `patch` again.

Expected:
- 1: `Dumping the guest's RAM to ...guest-ram.elf`, `Volatility reads 80 MB of guest RAM
  (viwo_guest.Guest); ...`, `Volatility done in <n> s; the RAM image is removed`; `failed:
  Volatility could not read the guest: ... Unable to validate the plugin requirements: [...kernel
  .layer_name..., ...symbol_table_name]`, hint `the guest's OS must be one Volatility knows (its
  kernel symbols)`; no `guest-ram.elf` left. Without Volatility installed the first line is
  `Installing Volatility 3 (pinned, into third_party/) for the first guest lookup`.
- 2: `processes` (pid, program, modules); `located` (pid, program, os, mode, base, modules);
  `status` shows `located` with `present: true`; the patch lands at the module's live base (ASLR)
  and is journalled with the process's dtb; `undo` restores it; after a restart the program is
  located again by name (`... is no longer where it was located ...; locating it again`).

## SQC-ISO-13 (P1) The patch options: `--snapshot`, `--wait`, `--hold`; a program that exits

Steps:
1. On the QEMU session of SQC-ISO-03: `patch --exe C:\sqc\_iso\prog\raw.bin --patchset C:\sqc\_iso\mark.patch.json --snapshot --wait 2 --hold 3`; read the journal; `rollback --name <the snapshot it names>`; `undo`.
2. With a real guest OS and a located program that exits when its bytes change: `patch --snapshot`.

Expected:
- 1: `Snapshot pre-patch-<yyyymmdd-hhmmss>: taken`, `Holding 1 edits for 3 s`; `snapshot:
  "pre-patch-..."`, `written: true`, `journalled: 1`, `reverts: 0` (nothing in this guest puts
  the bytes back; no wait needed: the page is resident); the rollback answers `journal: {"kept":
  0, "dropped": 1, "unread": 0}`; `undo` `restored: 0, edits: 0`.
- 2: `<program> exited after the patch; the guest is back at pre-patch-...`, the result has
  `exited: true`, `rolled_back: "pre-patch-..."` and the reconciled `journal`.

## SQC-ISO-14 (P1) Cold patching inside the guest: `deploy`, `restore`

Steps:
1. On the QEMU session of SQC-ISO-03: `deploy --patchset C:\sqc\_iso\mark.patch.json`; `deploy --guest-dir C:\Game`; `deploy --guest-dir C:\Game --patchset C:\sqc\_iso\mark.patch.json`; `restore --guest-dir C:\Game`.
2. With a real guest OS: QEMU with `qemu-ga` in the guest, or VirtualBox with Guest Additions and
   `--guest-user U` plus `VIWO_GUEST_PASSWORD`: `deploy --guest-dir <the program's folder>
   --patchset P`; check the file in the guest; `restore --guest-dir ...`; a wrong password.

Expected:
- 1: `invalid_request: deploy needs the program's folder in the guest` (exit 2); `invalid_request:
  deploy needs a --patchset` (exit 2); after about 10 s `unavailable: no guest agent answers:
  install qemu-ga in the guest (virtio-win guest tools on Windows) (timed out)` (exit 1);
  `restored: []` (nothing was kept).
- 2: `Pulled <file> from the guest (<n> bytes)`, `Wrote the patched <file> into the guest`,
  `deployed: [<file>]`; the guest's file carries the patched bytes; `restore` puts the original
  back; the password appears nowhere (output, log, files: masked `<secret>` in an error).

## SQC-ISO-15 (P1) `dump --program`

Steps: 1. On the QEMU session of SQC-ISO-03 (nothing located): `dump --program`. 2. With a real
guest OS and a located program: `dump --program --name prog1`.

Expected: 1: `invalid_request: locate the program first`, hint `isolate locate NAME`, exit 2.
2: `program`, `pid`, `folder` `...\dumps\prog1`, `files` (every module, Volatility's own
dumper); a page not resident is said (`Volatility wrote no module of pid ...`) when nothing came.

## SQC-ISO-16 (P1) Walls said by name in a running session

Steps (QEMU session of SQC-ISO-03 unless said):
1. `patch --patchset C:\sqc\_iso\mark.patch.json` (no `--exe`).
2. Start a session (terminal 1), end its QEMU from outside (`Stop-Process -Id <pid of
   session.json>`), then `status`.
3. `VIWO_L5=1 python -m unittest tests.test_isolation_real.RealQemuTests.test_a_process_view_walks_the_guests_own_page_tables`
   (an address nothing maps).

Expected: 1: `invalid_request: patch needs the program (--exe) and a --patchset`, exit 2. 2:
terminal 1 ends (`ended: "guest"`) and drops the record; `status` answers `not_found: no
isolation session runs in this workspace (none was started here)` (when another action finds the
record first: `(the QEMU of this session has exited)`) and `session.json` is gone. 3: `ok` (the read gives no bytes and the wall
`not_ready` with `not resident`). The WHPX snapshot refusal is SQC-ISO-06, the T3 refusals
SQC-ISO-02 and -17, a self-check that puts bytes back (`integrity_check`) and the all-or-nothing
put-back are unit-tested (`tests/test_isolation_bridge.py`).

## SQC-ISO-17 (P2) T3 LibVMI on a bare-metal Linux Xen/KVMi host

Steps: on a bare-metal Linux host running Xen, or KVM with KVMi, with LibVMI and `virsh`/`xl`:
`viwo isolate`; `start --tier libvmi --domain D [--kvmi-socket S]`; `status`, `pause`,
`resume`, `snapshot`, `rollback`; `locate`; `patch`; `undo`; `dump`; `stop`.

Expected: libvmi `ready: true`; the session attaches to the running domain (never boots it);
a raw-address patch without `locate` is refused (`T3 addresses guest memory through a located
program: isolate locate NAME first`); `stop` leaves the domain running.

## SQC-ISO-18 (P0) The real-tool tests

Steps: `$env:VIWO_L5 = "1"; $env:VIWO_QEMU = "<qemu-system-x86_64.exe>"`; `python -m unittest -v
tests.test_isolation_real tests.test_isolation_real_vbox tests.test_isolation_real_media`;
`VBoxManage list vms` before and after.

Expected: 9 tests, `OK` (the `locate` test is skipped when Volatility 3 is not installed under the
checkout's `third_party/`); no VM left registered that was not there before; no QEMU or
VirtualBox process left.

## Results

| ID | Result | Version | Notes | Tester | Date |
|----|--------|---------|-------|--------|------|
| SQC-ISO-01 | PASS | 1.41.2 | run on 1.40.2 plus this change; QEMU 11.1 of the pinned set via `VIWO_QEMU`; VirtualBox 7.2 installed, so `vbox` is ready; libvmi `not_ready` with the Windows detail | agent | 2026-12-02 |
| SQC-ISO-02 | PASS | 1.41.2 | steps 1-5 as written, exits 2, 1, 1, 2, 1 | agent | 2026-12-02 |
| SQC-ISO-03 | PASS | 1.41.2 | headless TCG; `session.json` and a 1.5 MB overlay; `busy` exits 1 | agent | 2026-12-02 |
| SQC-ISO-04 | PASS | 1.41.2 | each state checked by searching the dump (84,018,259 bytes, 1 hit each); rollback `journal: {kept 0, dropped 1, unread 0}`, then `undo` 0/0. On 1.40.2 without this change the rolled-back entry stayed: `undo` answered `restored: 0, edits: 1` and kept the journal until `stop` (the cross-session `2/2` of 1.36.0 is gone: start and stop clear the journal) | agent | 2026-12-02 |
| SQC-ISO-05 | PASS | 1.41.2 | terminal 1 `ended: "guest"`, exit 0; image hash unchanged; overlay (3.6 MB) and `dumps\` kept; `session.json`, `journal.jsonl` gone; no QEMU process | agent | 2026-12-02 |
| SQC-ISO-06 | PASS | 1.41.2 | `disk kept from before`; started on `whpx`; snapshot refused as written; patch journalled and undone under WHPX | agent | 2026-12-02 |
| SQC-ISO-07 | PASS | 1.41.2 | the one-shot says `up for this command only; it closes by itself when done` (1.40.2 without this change still said `viwo isolate stop ... ends it`); exit 0, no QEMU left, only `qemu\` in `iso2`; `--fresh` gave a new overlay | agent | 2026-12-02 |
| SQC-ISO-08 | PASS steps 1-6; NOT RUN the log lines | 1.41.2 | live server on port 8191; every answer as written. The `[FAILED] POST` lines were not seen: the server's output went to a file that was not flushed before the server was stopped | agent | 2026-12-02 |
| SQC-ISO-09 | PASS | 1.41.2 | headless Edge driven over the DevTools protocol; step 4's body captured with the request held back (nothing started); START now sends tier, accelerator, memory, CPUs, every switch, and the snapshot only when SNAPSHOT is on | agent | 2026-12-02 |
| SQC-ISO-10 | PASS steps 1-5, 7; FAIL step 6 (another defect) | 1.44.1 | step 4 reproduced first on 1.40.2 plus the journal change: terminal 1 printed `ended: "guest"` during the rollback, `status` `not_found`, the VM ran orphaned and the next `start` failed `VBoxManage registervm: ...OpenMachine...`. Now terminal 1 holds through two rollbacks, `status` `running: true`, a `status` during the power-off `busy` (record kept), `nosuch` refused with the VM running; journal `kept 0, dropped 1`. Step 5: stop, terminal 1 `ended: "guest"` exit 0, no traceback, `list vms` back to its first state, image hash unchanged, VM folder kept. A VM left running with no record (holder killed, record removed) was powered off, unregistered and said by the next `start`. Step 6: the stop is clean, but the real-mode patch still answers `written: false` (`VirtualBox gdb stub: vCPU 0's registers are unreadable`), not this change. Step 7 as written | agent | 2026-12-02 |
| SQC-ISO-11 | PASS steps 1-2; PASS step 3 | 1.44.1 | steps 1-2 as in the earlier run. Step 3 with the start fix: both tests `ok` in 10 of 10 runs in a row (`Ran 2 tests in ~12 s`, `OK` each) and 3 of 3 with every CPU loaded (3 spinners per core); no QEMU left, `list vms` only `viwo-win11-build` after each run. The `busy` came from QEMU's greeting arriving after the client's fixed 3 s, read as a held channel; reproduced on demand (a real QEMU suspended after it listened: `QmpBusy` after 3.0 s; a stand-in QEMU greeting after 3.5 s: `start` raised `busy` and left it running) | agent | 2026-12-02 |
| SQC-ISO-12 | PASS step 1; NOT RUN step 2 | 1.41.2 | step 1 as written; Volatility 3 was not installed in this checkout, so the first `locate` installed it by itself (pinned download into `third_party/volatility3/`). Step 2: no guest OS is installed on this machine | agent | 2026-12-02 |
| SQC-ISO-13 | PASS step 1; NOT RUN step 2 | 1.41.2 | `pre-patch-20261202-032705` taken, `reverts: 0`, rollback dropped the edit from the journal. Step 2 needs a real guest OS and a program that exits (unit-tested: `tests/test_isolation_patching.py`) | agent | 2026-12-02 |
| SQC-ISO-14 | PASS step 1; NOT RUN step 2 | 1.41.2 | the agent wait ended after about 10 s as written. Step 2 needs a guest OS with `qemu-ga` or Guest Additions | agent | 2026-12-02 |
| SQC-ISO-15 | PASS step 1; NOT RUN step 2 | 1.41.2 | step 2 needs a guest OS and a located program | agent | 2026-12-02 |
| SQC-ISO-16 | PASS | 1.41.2 | step 2: terminal 1 ended first and dropped the record, so `(none was started here)`; step 3 `ok` in the SQC-ISO-18 run | agent | 2026-12-02 |
| SQC-ISO-17 | NOT RUN | 1.41.2 | needs a bare-metal Linux Xen/KVMi host with LibVMI; on this Windows machine the tier is not ready and says so (SQC-ISO-01, -02 step 5, -08 step 2); the tier is unit-tested with a fake LibVMI worker and fake `virsh`/`xl` | agent | 2026-12-02 |
| SQC-ISO-18 | PASS | 1.44.1 | run from a worktree, as two runs: `tests.test_isolation_real tests.test_isolation_real_vbox` `Ran 7 tests`, `OK (skipped=1)` (the `locate` test: no Volatility 3 under that worktree's `third_party/`), then `tests.test_isolation_real_media` 10 times in a row, `Ran 2 tests`, `OK` each: 9 tests, none failed. `list vms` before and after: `viwo-win11-build` only; no QEMU or VirtualBox process left | agent | 2026-12-02 |
