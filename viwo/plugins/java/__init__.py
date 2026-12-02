"""Java applications: `.jar`, `.war` and `.ear` archives (zip with a `META-INF/` manifest). They
extract and rebuild through the stdlib zip path (every entry kept, edited ones replaced, the
compression method preserved), so resources, `.properties`, `.class` bytecode and manifests all
come out and go back. The engine loads nothing over a jar: it is rewritten in the patched copy
(doc 18.3), read back after writing.

The bytecode is an analysis target (doc 6.1, `jvm_bytecode` for jadx): each archive as it is,
and the loose `.class` files together."""

from pathlib import Path

from viwo.backends.archives import ZipBackend
from viwo.backends.packers import ZipPacker
from viwo.contracts.analysis import AnalysisTarget, target_key
from viwo.contracts.plugin import EnginePlugin, GameProbe, PluginManifest
from viwo.contracts.slots import SlotDefinition
from viwo.contracts.types import DetectionResult

MANIFEST = PluginManifest(
    "java",
    "Java (jar / war / ear)",
    "0.1.0",
    engine_type="java",
    priority=3,
    description="Java .jar/.war/.ear archives: extract and rebuild; jars and classes to Java "
    "source through jadx (analysis)",
    capabilities=("detect", "unpack", "pack"),
)
SUFFIXES = (".jar", ".war", ".ear")
RUNTIMES = ("java.exe", "javaw.exe", "jvm.dll", "libjvm.so", "server/libjvm.so")
CLASS = b"\xca\xfe\xba\xbe"
MAX_CLASSES = 20000  # loose classes in one target; more are named in its label


def shown(probe: GameProbe, path: Path) -> bool:
    """Not under a dot folder (a workspace's trash, metadata and earlier results)."""
    return not any(part.startswith(".") for part in path.relative_to(probe.root).parts[:-1])


def bytecode_targets(probe: GameProbe) -> list[AnalysisTarget]:
    """Each jar/war/ear, then every loose class file as one target (doc 6.1)."""
    out = [
        AnalysisTarget(target_key(jar), "jvm_bytecode", (jar,), "java")
        for jar in probe.with_suffix(*SUFFIXES)
        if shown(probe, jar) and probe.head(jar, 2) == b"PK"
    ]
    classes = [p for p in probe.with_suffix(".class") if shown(probe, p)]
    classes = [p for p in classes if probe.head(p, 4) == CLASS]
    if classes:
        label = f"{len(classes)} class file(s)"
        if len(classes) > MAX_CLASSES:
            label = f"the first {MAX_CLASSES} of {len(classes)} class files (the rest left out)"
        kept = tuple(classes[:MAX_CLASSES])
        out.append(AnalysisTarget("java-classes", "jvm_bytecode", kept, "java", label))
    return out


class JarBackend(ZipBackend):
    backend_id, owner, license = "jar-builtin", "java", "PSF-2.0"


class JarPacker(ZipPacker):
    backend_id, owner, license = "jar-packer", "java", "PSF-2.0"


SLOTS = (
    SlotDefinition("unarchive.jar", "unarchive", "java", "jar-builtin", suffixes=SUFFIXES),
    SlotDefinition("pack.jar", "pack", "java", "jar-packer"),
)


class JavaPlugin(EnginePlugin):
    manifest = MANIFEST

    def detect(self, probe: GameProbe) -> DetectionResult:
        evidence = []
        jars = [p for suffix in SUFFIXES for p in probe.with_suffix(suffix)[:20]]
        if any(probe.head(p, 2) == b"PK" for p in jars[:20]):
            evidence.append("Java archives (.jar/.war/.ear)")
        strong = bool(evidence)
        if probe.has_name(*RUNTIMES):
            evidence.append("Java runtime")
        score = 0.85 if strong else (0.5 if evidence else 0.0)
        return DetectionResult("java", score, tuple(evidence), "java")

    def analysis_targets(self, probe: GameProbe):
        return bytecode_targets(probe)

    def slot_definitions(self):
        return SLOTS

    def pack_slot(self, unarchive_slot: str) -> str:
        return "pack.jar" if unarchive_slot == "unarchive.jar" else ""

    def backends(self):
        return (JarBackend(), JarPacker())
