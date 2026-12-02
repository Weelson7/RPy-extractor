"""The native libraries of an Android package as analysis targets (doc 6.1): every ELF shared
object under `lib/<abi>/` (an unpacked APK, bundle or app bundle), or anywhere in a folder that
holds an unpacked binary AndroidManifest.xml (a ViWo workspace groups them under so/). One
native_binary target each for Ghidra, the ABI from its ELF header in the key, the label and the
`arch` hint, the preferred ABI first. Like the generic plugin's executables, at most CAP are
proposed; the rest are counted in a note, never dropped silently."""

from viwo.backends.elf import abi_rank, elf_abi
from viwo.contracts.analysis import AnalysisTarget, TargetNote, target_key
from viwo.contracts.plugin import GameProbe

from .axml import is_axml

CAP = 50


def native_targets(probe: GameProbe) -> list:
    """`native_binary` targets for the package's `.so` files, and a note past CAP."""
    manifests = probe.find("AndroidManifest.xml", limit=5)
    unpacked = any(is_axml(probe.head(p, 8)) for p in manifests)
    found = []
    for path in probe.with_suffix(".so")[:2000]:
        in_lib = path.parent.parent.name.lower() == "lib"
        if (unpacked or in_lib) and (abi := elf_abi(probe.head(path, 20))):
            found.append((abi_rank(abi), abi, path))
    found.sort(key=lambda item: item[:2] + (item[2].name.lower(),))
    out: list = []
    keys: set[str] = set()
    for _, abi, path in found[:CAP]:
        key = f"{abi}-{target_key(path)}"
        key = key if key not in keys else f"{key}-{len(keys)}"  # two packages in one folder
        keys.add(key)
        label = f"{path.name} ({abi})"
        out.append(AnalysisTarget(key, "native_binary", (path,), "android", label, {"arch": abi}))
    if len(found) > CAP:
        text = f"{len(found)} native libraries: the first {CAP} are targets (preferred ABI "
        text += f"first), {len(found) - CAP} are not"
        out.append(TargetNote("android", text))
    return out
