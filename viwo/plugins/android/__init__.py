"""Android packages, static arm only (owner, 2026-11-23: APK support, no mobile runtime). An APK
is a zip whose root holds a binary `AndroidManifest.xml`: identified by that content, whatever
its name. The bundle forms (`.xapk`, `.apks`, `.apkm`: zips of APKs and expansion files) unpack
to their APKs and OBBs, which the unpack loop then opens in turn; an OBB expansion file is a zip
(a Godot `.pck` or anything else is left to the readers that know it). Binary XML and
`resources.arsc` decode to text XML and JSON and go back (decoders.py); the packages are rebuilt
member-faithful and zipaligned, an APK then re-signed (pack.py, sign.py). The engines inside
(Unity, Unreal, Godot) are found by the wrapper re-detection (doc 3.1). The code is an
analysis target (doc 6.1, `jvm_bytecode` for jadx): each folder's `classes*.dex` together, and
an APK not yet extracted as itself. Nothing here touches a device."""

import re
import zipfile
from pathlib import Path

from viwo.backends.archives import ZipBackend
from viwo.contracts.analysis import AnalysisTarget, target_key
from viwo.contracts.plugin import EnginePlugin, GameProbe, PluginManifest, PluginOption
from viwo.contracts.slots import Match, SlotDefinition
from viwo.contracts.types import DetectionResult, Outcome, OutcomeKind

from .axml import is_axml
from .decoders import SLOTS as DECODE_SLOTS
from .decoders import ArscDecoder, AxmlDecoder
from .native import native_targets
from .pack import SLOTS as PACK_SLOTS
from .pack import ApkPacker, BundlePacker, ObbPacker

MANIFEST = PluginManifest(
    "android",
    "Android packages (APK, OBB, XAPK/APKS/APKM)",
    "0.1.0",
    engine_type="android",
    priority=12,
    options=(
        PluginOption("keystore", "Keystore that signs a rebuilt APK (empty: debug key)", "path"),
        PluginOption("key_alias", "Alias of the signing key in that keystore", "string"),
        PluginOption("keystore_password", "Password of the keystore", "secret"),
        PluginOption("key_password", "Password of the key (empty: the keystore's)", "secret"),
    ),
    description="Android APK/OBB/bundles: unpack, binary XML and resources.arsc decoded and "
    "back, rebuilt zipaligned and re-signed (static only, no device)",
    capabilities=("detect", "unpack", "decode", "pack"),
    dependencies=("uber-apk-signer",),
)
LOCAL = b"PK\x03\x04"
MANIFEST_NAME = "AndroidManifest.xml"
BUNDLES = (".xapk", ".apks", ".apkm")
BUNDLE_MARKS = ("manifest.json", "info.json", "toc.pb")
PACKAGES = (".apk", *BUNDLES, ".obb")
ZIP_ERRORS = (OSError, ValueError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile)
DEX = b"dex\n"
CODE = re.compile(r"classes\d*\.dex")


def _kind(path: Path) -> str:
    """ "apk", "apks" (a bundle) or "" from the zip's own members."""
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if MANIFEST_NAME in names:
            with zf.open(MANIFEST_NAME) as fh:
                return "apk" if is_axml(fh.read(8)) else ""
    apks = any(n.lower().endswith(".apk") for n in names)
    marked = path.suffix.lower() in BUNDLES or any(n in BUNDLE_MARKS for n in names)
    return "apks" if apks and marked else ""


def identify_android(path: Path, head: bytes, tail: bytes) -> Match | None:
    if not head.startswith(LOCAL):
        return None
    try:
        kind = _kind(path)
    except ZIP_ERRORS:
        return None
    if kind:
        return Match(f"unarchive.{kind}", path)
    return Match("unarchive.obb", path) if path.suffix.lower() == ".obb" else None


def shown(probe: GameProbe, path: Path) -> bool:
    """Not under a dot folder (a workspace's trash, metadata and earlier results)."""
    return not any(part.startswith(".") for part in path.relative_to(probe.root).parts[:-1])


def _apk_with_code(path: Path) -> bool:
    """An APK (by content) whose root holds `classes*.dex`: a split of resources only has no
    code to decompile."""
    try:
        if _kind(path) != "apk":
            return False
        with zipfile.ZipFile(path) as zf:
            return any(CODE.fullmatch(name) for name in zf.namelist())
    except ZIP_ERRORS:
        return False


def dex_targets(probe: GameProbe) -> list[AnalysisTarget]:
    """One target per folder of dex files (doc 6.1): an unpacked APK's `classes*.dex` or a
    workspace's `dex/` group, decompiled together so the references between them resolve."""
    folders: dict[Path, list[Path]] = {}
    for path in probe.with_suffix(".dex"):
        if shown(probe, path) and probe.head(path, 4) == DEX:
            folders.setdefault(path.parent, []).append(path)
    out = []
    for folder, dexes in folders.items():
        rel = folder.relative_to(probe.root).as_posix()
        key = "dex" if rel == "." else target_key(Path(f"{rel}-dex".replace("/", "-")))
        label = f"{len(dexes)} dex file(s) in {'the folder' if rel == '.' else rel + '/'}"
        out.append(AnalysisTarget(key, "jvm_bytecode", tuple(sorted(dexes)), "android", label))
    return out


def apk_targets(probe: GameProbe) -> list[AnalysisTarget]:
    """Each APK that holds code, as it is (jadx reads the package itself)."""
    return [
        AnalysisTarget(target_key(apk), "jvm_bytecode", (apk,), "android", f"{apk.name} (code)")
        for apk in probe.with_suffix(".apk")
        if shown(probe, apk) and probe.head(apk, 4) == LOCAL and _apk_with_code(apk)
    ]


class ApkZip(ZipBackend):
    backend_id, owner, license = "apk-zip", "android", "PSF-2.0"


class BundleZip(ZipBackend):
    """A bundle's APKs and OBBs; an encrypted one (some `.apkm`) needs its key, never broken."""

    backend_id, owner, license = "apks-zip", "android", "PSF-2.0"

    def extract(self, archive, dest, ctx) -> Outcome:
        try:
            with zipfile.ZipFile(archive) as zf:
                locked = any(info.flag_bits & 0x1 for info in zf.infolist())
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            return Outcome(OutcomeKind.FAILED, error=str(exc)[:300])
        if locked:
            return Outcome(OutcomeKind.NEEDS_KEY, error="the bundle's members are encrypted")
        return super().extract(archive, dest, ctx)


class ObbZip(ZipBackend):
    backend_id, owner, license = "obb-zip", "android", "PSF-2.0"


def _unarchive(kind: str, backend: str) -> SlotDefinition:
    return SlotDefinition(f"unarchive.{kind}", "unarchive", "android", backend,
                          identify=identify_android if kind == "apk" else None)  # fmt: skip


SLOTS = (_unarchive("apk", "apk-zip"), _unarchive("apks", "apks-zip"), _unarchive("obb", "obb-zip"))
PACKS = {"unarchive.apk": "pack.apk", "unarchive.apks": "pack.apks", "unarchive.obb": "pack.obb"}


class AndroidPlugin(EnginePlugin):
    manifest = MANIFEST

    def detect(self, probe: GameProbe) -> DetectionResult:
        evidence = []
        found = [p for p in probe.with_suffix(*PACKAGES)[:40] if probe.head(p, 4) == LOCAL]
        if any(p.suffix.lower() != ".obb" for p in found):
            evidence.append("Android packages (APK or bundle)")
        if any(p.suffix.lower() == ".obb" for p in found):
            evidence.append("Android expansion files (.obb)")
        manifests = probe.find(MANIFEST_NAME, limit=5)
        unpacked = any(is_axml(probe.head(p, 8)) for p in manifests)
        if unpacked:
            evidence.append("an unpacked APK (binary AndroidManifest.xml)")
        strong = any(p.suffix.lower() != ".obb" for p in found)
        score = 0.9 if strong else (0.6 if evidence else 0.0)
        return DetectionResult("android", score, tuple(evidence), "android")

    def analysis_targets(self, probe: GameProbe):
        """Doc 6.1: the app's Dalvik code for jadx (dex files by folder, and the APKs), then
        the package's native libraries, one target per `.so` (native.py)."""
        return [*dex_targets(probe), *apk_targets(probe), *native_targets(probe)]

    def slot_definitions(self):
        return (*SLOTS, *PACK_SLOTS, *DECODE_SLOTS)

    def backends(self):
        packers = (ApkPacker(), BundlePacker(), ObbPacker())
        return (ApkZip(), BundleZip(), ObbZip(), *packers, AxmlDecoder(), ArscDecoder())

    def pack_slot(self, unarchive_slot: str) -> str:
        return PACKS.get(unarchive_slot, "")
