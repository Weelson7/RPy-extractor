"""Unity IL2CPP inside an Android package (doc 6.1): `lib/<abi>/libil2cpp.so` with
`assets/bin/Data/Managed/Metadata/global-metadata.dat`, in an unpacked APK, the APKs of an
unpacked bundle side by side (the ABI split holds the code, the base the metadata) or a ViWo
workspace (files grouped by extension, renamed on a collision). The ABI comes from each binary's
ELF header and each binary pairs with the nearest metadata, so no folder structure is needed:
one il2cpp target per binary. Cpp2IL takes an Android build through its force options, which
need the Unity version: read from the header of the nearest globalgamemanagers, data.unity3d or
.assets file (the `engine_version` hint). A half pair, an ABI without the binary and metadata
without the IL2CPP magic are said (TargetNote), never dropped."""

import re
from pathlib import Path

from viwo.backends.elf import abi_rank, elf_abi
from viwo.contracts.analysis import AnalysisTarget, TargetNote
from viwo.contracts.plugin import GameProbe

META_MAGIC = b"\xaf\x1b\xb1\xfa"
VERSION = re.compile(rb"(\d{1,4}\.\d{1,3}\.\d{1,3}[abfpx]\d{1,3})\0")  # 2021.3.5f1, 6000.0.2f1


def _shared(anchor: Path, path: Path) -> int:
    """How many leading path parts two paths share: the nearer, the more."""
    count = 0
    for a, b in zip(anchor.parts, path.parts):
        if a != b:
            break
        count += 1
    return count


def _nearest(anchor: Path, paths: list[Path]) -> list[Path]:
    return sorted(paths, key=lambda p: -_shared(anchor, p))  # stable: the first found wins a tie


def unity_version(probe: GameProbe, near: Path) -> str:
    """The Unity version in the header of the nearest serialized file or UnityFS bundle."""
    names = ("globalgamemanagers*", "data*.unity3d")
    sources = [p for name in names for p in probe.find(name, 20)] + probe.with_suffix(".assets")[
        :50
    ]
    for path in _nearest(near, sources):
        if found := VERSION.search(probe.head(path, 128)):
            return found.group(1).decode("ascii")
    return ""


def _rel(probe: GameProbe, path: Path) -> str:
    return path.relative_to(probe.root).as_posix()


def _unique(key: str, keys: set[str]) -> str:
    """`key`, or `key-2`, `key-3`... when two binaries share an ABI (two games in one folder)."""
    index = 1
    while (found := key if index == 1 else f"{key}-{index}") in keys:
        index += 1
    keys.add(found)
    return found


def _notes(probe: GameProbe, sos, libs, metas) -> list[TargetNote]:
    rel = lambda p: _rel(probe, p)  # noqa: E731
    if not libs:
        half = ": IL2CPP metadata without a libil2cpp.so beside it: no il2cpp target"
        return [TargetNote("unity", rel(meta) + half) for meta in metas]
    half = ": no global-metadata.dat: no il2cpp target"
    notes = [TargetNote("unity", f"{rel(lib)} ({abi}){half}") for lib, abi in libs if not metas]
    for abi in sorted({abi for _, abi in sos} - {abi for _, abi in libs}, key=abi_rank):
        notes.append(TargetNote("unity", f"{abi}: native libraries but no libil2cpp.so"))
    for meta in metas:
        if probe.head(meta, 4) != META_MAGIC:
            text = f"{rel(meta)} does not start with AF 1B B1 FA: encrypted or obfuscated"
            notes.append(TargetNote("unity", text + "; Cpp2IL will likely fail on it"))
    return notes


def apk_il2cpp(probe: GameProbe) -> list:
    """One il2cpp target per libil2cpp.so (ABI in the key, label and `arch` hint), and notes."""
    sos = [(p, elf_abi(probe.head(p, 20))) for p in probe.with_suffix(".so")[:2000]]
    sos = [(p, abi) for p, abi in sos if abi]
    libs = [(p, abi) for p, abi in sos if p.name.lower().startswith("libil2cpp")]
    libs.sort(key=lambda pair: abi_rank(pair[1]))
    metas = probe.find("global-metadata*.dat", 20)
    if not libs and not any(p.name.lower().startswith("libunity") for p, _ in sos):
        metas = [m for m in metas if "assets/bin/data/" in _rel(probe, m).lower()]  # Android's
    out: list = _notes(probe, sos, libs, metas)
    keys: set[str] = set()
    for lib, abi in libs if metas else ():
        meta = _nearest(lib, metas)[0]
        version = unity_version(probe, meta)
        key = _unique(f"il2cpp-{abi}", keys)
        label = f"IL2CPP {abi} ({lib.name} + {meta.name})"
        hints = {"arch": abi, **({"engine_version": version} if version else {})}
        out.append(AnalysisTarget(key, "il2cpp", (lib, meta), "unity", label, hints))
        if not version:
            text = f"{key}: no Unity version found beside {meta.name}: run it with "
            out.append(TargetNote("unity", text + "--set unity_version=<version>"))
    return out
