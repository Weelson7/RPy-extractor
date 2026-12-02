"""L3: a Unity IL2CPP game inside an Android package as analysis targets (doc 6.1): one il2cpp
target per ABI (libil2cpp.so + global-metadata.dat, the Unity version from the data headers)
from an unpacked APK, an unpacked bundle, an app bundle and an extracted workspace; the
package's native libraries as native_binary targets; every half pair, missing ABI and encrypted
metadata said; Cpp2IL run through its force options (a fake Cpp2IL checks the command line)."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

from tests import android_build as b
from tests.helpers import runtime, tree_hashes
from tests.test_analysis import script
from viwo.backends.elf import abi_rank, elf_abi
from viwo.contracts import ViwoError
from viwo.contracts.analysis import AnalysisTarget, TargetNote
from viwo.core.analysis import AnalysisRequest, analyze, targets_for
from viwo.core.analysis.managed import cpp2il_inputs
from viwo.core.pipeline.probe import FolderProbe
from viwo.plugins.android import AndroidPlugin
from viwo.plugins.android.native import CAP
from viwo.plugins.unity import UnityPlugin
from viwo.plugins.unity.apk import unity_version

MACHINES = {"arm64-v8a": (2, 183), "armeabi-v7a": (1, 40), "x86_64": (2, 62), "x86": (1, 3)}
META = b"\xaf\x1b\xb1\xfa" + struct.pack("<I", 29) + bytes(64)
DATA = "assets/bin/Data/"
METAPATH = DATA + "Managed/Metadata/global-metadata.dat"
UNITYFS = b"UnityFS\0" + struct.pack(">I", 8) + b"5.x.x\0" + b"2022.3.10f1\0" + bytes(32)
# a serialized file (format 22): the Unity version string after the 48-byte header
SERIALIZED = struct.pack(">IIII", 0, 0, 22, 0) + bytes(32) + b"6000.0.23f1\0" + bytes(16)
FAKE_CPP2IL = """#!{python}
import sys
from pathlib import Path
args = sys.argv[1:]
opt = lambda name: args[args.index(name) + 1]
assert "--game-path" not in args, args
assert Path(opt("--force-binary-path")).read_bytes().startswith(b"\\x7fELF"), args
assert Path(opt("--force-metadata-path")).name == "global-metadata.dat", args
out = Path(opt("--output-to"))
out.mkdir(parents=True, exist_ok=True)
(out / "Assembly-CSharp.dll").write_bytes(b"MZ")
print("unity", opt("--force-unity-version"))
"""


def elf(abi: str, big: bool = False) -> bytes:
    cls, machine = MACHINES.get(abi, (1, 8))
    order = ">" if big else "<"
    head = b"\x7fELF" + bytes([cls, 2 if big else 1, 1]) + bytes(9)
    return head + struct.pack(f"{order}HHI", 3, machine, 1) + bytes(40)


def apk(abis=("arm64-v8a", "armeabi-v7a"), version: bytes = UNITYFS) -> dict[str, bytes]:
    """The members of a Unity IL2CPP APK (no classes.dex needed here)."""
    members = {"AndroidManifest.xml": b.manifest(), METAPATH: META}
    if version:
        members[DATA + "data.unity3d"] = version
    for abi in abis:
        for lib in ("libil2cpp.so", "libunity.so", "libmain.so"):
            members[f"lib/{abi}/{lib}"] = elf(abi)
    return members


def lay(root: Path, members: dict[str, bytes]) -> Path:
    for name, data in members.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def proposals(root: Path) -> tuple[dict[str, AnalysisTarget], list[str]]:
    probe = FolderProbe(root)
    found = [*UnityPlugin().analysis_targets(probe), *AndroidPlugin().analysis_targets(probe)]
    targets = {t.key: t for t in found if isinstance(t, AnalysisTarget)}
    return targets, [n.text for n in found if isinstance(n, TargetNote)]


class ElfTests(unittest.TestCase):
    def test_the_abi_comes_from_the_elf_header(self) -> None:
        for abi in MACHINES:
            self.assertEqual(elf_abi(elf(abi)), abi)
            self.assertEqual(elf_abi(elf(abi, big=True)), abi)  # e_machine in its byte order
        self.assertEqual(elf_abi(elf("mips")), "elf-8")
        self.assertEqual(elf_abi(b"\x7fELF\x02"), "")  # too short to tell
        self.assertEqual(elf_abi(b"MZ" + bytes(40)), "")
        self.assertEqual(
            sorted(["x86", "elf-8", "arm64-v8a"], key=abi_rank), ["arm64-v8a", "x86", "elf-8"]
        )


class TargetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_an_unpacked_apk_gives_one_il2cpp_target_per_abi_and_its_libraries(self) -> None:
        game = lay(self.root / "game", apk())
        targets, notes = proposals(game)
        self.assertEqual(notes, [])
        one = targets["il2cpp-arm64-v8a"]
        self.assertEqual((one.kind, one.owner, one.layout), ("il2cpp", "unity", ()))
        self.assertEqual([p.name for p in one.paths], ["libil2cpp.so", "global-metadata.dat"])
        self.assertEqual(one.hints, {"arch": "arm64-v8a", "engine_version": "2022.3.10f1"})
        self.assertIn("arm64-v8a", one.label)
        self.assertEqual(targets["il2cpp-armeabi-v7a"].paths[0].parent.name, "armeabi-v7a")
        native = sorted(k for k, t in targets.items() if t.kind == "native_binary")
        self.assertEqual(len(native), 6)
        lib = targets["arm64-v8a-libunity-so"]
        self.assertEqual(
            (lib.owner, lib.hints, lib.label),
            ("android", {"arch": "arm64-v8a"}, "libunity.so (arm64-v8a)"),
        )

    def test_a_split_bundle_an_app_bundle_and_the_version_from_a_serialized_file(self) -> None:
        members = apk(("arm64-v8a",), SERIALIZED)
        base = {k: v for k, v in members.items() if not k.startswith("lib/")}
        split = {k: v for k, v in members.items() if k.startswith("lib/")}
        split["AndroidManifest.xml"] = b.manifest()
        bundle = self.root / "bundle"
        lay(bundle / "base", base)
        lay(bundle / "split_config.arm64_v8a", split)
        lay(bundle / "split_config.xxhdpi", {"AndroidManifest.xml": b.manifest()})
        targets, notes = proposals(bundle)
        one = targets["il2cpp-arm64-v8a"]
        self.assertEqual(one.paths[1], bundle / "base" / METAPATH)
        self.assertEqual(one.hints["engine_version"], "6000.0.23f1")
        aab = {f"base/{k}": v for k, v in apk(("x86_64",)).items() if k != "AndroidManifest.xml"}
        targets, notes = proposals(lay(self.root / "aab", aab))
        self.assertEqual(
            sorted(targets),
            ["il2cpp-x86_64", "x86_64-libil2cpp-so", "x86_64-libmain-so", "x86_64-libunity-so"],
        )
        self.assertEqual(notes, [])

    def test_every_half_pair_missing_abi_and_encrypted_metadata_is_said(self) -> None:
        only_meta = lay(self.root / "meta", {METAPATH: META})
        self.assertIn("without a libil2cpp.so", proposals(only_meta)[1][0])
        members = {k: v for k, v in apk().items() if k != METAPATH}
        targets, notes = proposals(lay(self.root / "code", members))
        self.assertNotIn("il2cpp-arm64-v8a", targets)
        self.assertEqual(len(notes), 2)
        self.assertTrue(all("no global-metadata.dat" in n for n in notes), notes)
        self.assertIn("arm64-v8a-libil2cpp-so", targets)  # the binary stays a native target
        members = apk(("arm64-v8a",), b"")
        members[METAPATH] = b"\x00\x11" + META[2:]
        members["lib/x86/libunity.so"] = elf("x86")
        members[DATA + "globalgamemanagers"] = bytes(64)  # no version in it: none is guessed
        targets, notes = proposals(lay(self.root / "odd", members))
        self.assertNotIn("engine_version", targets["il2cpp-arm64-v8a"].hints)
        text = "\n".join(notes)
        for said in (
            "x86: native libraries but no libil2cpp.so",
            "encrypted or obfuscated",
            "--set unity_version=",
        ):
            self.assertIn(said, text)

    def test_a_windows_player_and_a_mono_apk_are_unchanged(self) -> None:
        win = self.root / "win"
        lay(
            win,
            {
                "G_Data/il2cpp_data/Metadata/global-metadata.dat": META,
                "GameAssembly.dll": b"MZ",
                "G.exe": b"MZ",
            },
        )
        targets, notes = proposals(win)
        self.assertEqual((sorted(targets), notes), (["gameassembly"], []))
        mono = {k: v for k, v in apk(("arm64-v8a",)).items() if "il2cpp" not in k.lower()}
        mono[DATA + "Managed/Assembly-CSharp.dll"] = b"MZ"
        mono.pop(METAPATH)
        targets, notes = proposals(lay(self.root / "mono", mono))
        self.assertEqual(targets["assembly-csharp"].kind, "dotnet_assembly")
        self.assertEqual(notes, [])
        self.assertFalse(any(t.kind == "il2cpp" for t in targets.values()))

    def test_two_games_in_one_folder_pair_by_nearness(self) -> None:
        lay(self.root / "two" / "a", apk(("arm64-v8a",)))
        lay(self.root / "two" / "b", apk(("arm64-v8a",)))
        targets, _ = proposals(self.root / "two")
        first, second = targets["il2cpp-arm64-v8a"], targets["il2cpp-arm64-v8a-2"]
        for target in (first, second):
            self.assertEqual(target.paths[0].parents[2], target.paths[1].parents[5])
        self.assertNotEqual(first.paths[0], second.paths[0])
        self.assertEqual(unity_version(FolderProbe(self.root / "two"), self.root), "2022.3.10f1")

    def test_native_libraries_past_the_cap_are_counted_and_strays_left_alone(self) -> None:
        many = {f"lib/arm64-v8a/lib{i:03}.so": elf("arm64-v8a") for i in range(CAP + 3)}
        many["lib/arm64-v8a/notelf.so"] = b"just text"
        many["plugins/libstray.so"] = elf("arm64-v8a")  # no lib/<abi>/, no manifest: not ours
        targets, notes = proposals(lay(self.root / "many", many))
        self.assertEqual(len(targets), CAP)
        self.assertEqual(
            notes,
            [
                f"{CAP + 3} native libraries: the first {CAP} are targets "
                "(preferred ABI first), 3 are not"
            ],
        )
        self.assertNotIn("arm64-v8a-libstray-so", targets)
        twice = {f"{p}/lib/x86/libgame.so": elf("x86") for p in ("a", "b")}
        self.assertEqual(
            sorted(proposals(lay(self.root / "twice", twice))[0]),
            ["x86-libgame-so", "x86-libgame-so-1"],
        )


class WorkspaceAndRunTests(unittest.TestCase):
    """The extracted workspace (files grouped by extension) lists the same targets, the notes
    reach `problems`, and Cpp2IL runs on them through its force options."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        fake = script(self.root / "cpp2il", "Cpp2IL", FAKE_CPP2IL.format(python=sys.executable))
        ini = "[startup]\nfeatures = extraction, analysis\n[plugins]\nunity = on\nandroid = on\n"
        self.rt = runtime(self.root, ini + f"[tools]\ncpp2il = {fake}\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_an_extracted_apk_is_listed_and_analysed(self) -> None:
        from viwo.contracts import CancelToken, ExtractionRequest
        from viwo.core.pipeline.runner import extract

        game = self.root / "Game"
        game.mkdir()
        members = apk()
        members[METAPATH] = b"\x00" + META[1:]  # encrypted: still a target, and said
        (game / "game.apk").write_bytes(b.zip_of(members, tuple(members)))
        ws = self.root / "ws"
        extract(self.rt, ExtractionRequest(str(game), str(ws)), "j", lambda e: None, CancelToken())
        problems: list[str] = []
        found = {t.key: t for t in targets_for(self.rt, ws, problems)}
        self.assertEqual(found["il2cpp-armeabi-v7a"].paths[0].name, "libil2cpp__1.so")
        self.assertEqual(found["il2cpp-armeabi-v7a"].hints["arch"], "armeabi-v7a")
        self.assertIn("armeabi-v7a-libunity-1-so", found)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("plugin unity: dat/global-metadata.dat"), problems)
        before = tree_hashes(ws)
        report = analyze(self.rt, AnalysisRequest(ws, self.root / "out", "il2cpp-arm64-v8a"))
        self.assertEqual(
            (report["backend"], report["artifacts"]), ("cpp2il", ["Assembly-CSharp.dll"])
        )
        self.assertEqual(tree_hashes(ws), before)

    def test_the_version_option_overrides_and_its_absence_is_said(self) -> None:
        from types import SimpleNamespace

        from viwo.cli_check import analyze_command

        game = lay(self.root / "g", apk(("arm64-v8a",), b""))
        listed = analyze_command(self.rt, SimpleNamespace(game=game, list=True, target=None))
        self.assertIn("il2cpp-arm64-v8a", [t["key"] for t in listed.data["targets"]])
        self.assertIn("unity_version", listed.data["problems"][0])  # `viwo analyze --list`
        req = AnalysisRequest(game, self.root / "out", "il2cpp-arm64-v8a")
        with self.assertRaises(ViwoError) as err:
            analyze(self.rt, req)
        self.assertIn("unity_version", err.exception.message)
        req.options["unity_version"] = "2019.4.40f1"
        events = []
        analyze(self.rt, req, events.append)
        self.assertTrue(any("unity 2019.4.40f1" in e.message for e in events))

    def test_the_inputs_cpp2il_gets_for_each_kind_of_target(self) -> None:
        class Ctx:
            options: dict = {}
            scratch = self.root / "scratch"

        paths = (self.root / "GameAssembly.dll", self.root / "global-metadata.dat")
        windows = AnalysisTarget(
            "k",
            "il2cpp",
            paths,
            "unity",
            hints={"engine_version": "1"},
            layout=("GameAssembly.dll", "x/global-metadata.dat"),
        )
        for path in paths:
            path.write_bytes(b"x")
        self.assertEqual(cpp2il_inputs(windows, Ctx())[0], "--game-path")  # the hint is not used
        Ctx.options = {"unity_version": "2020.1.1f1"}
        self.assertEqual(cpp2il_inputs(windows, Ctx())[-1], "2020.1.1f1")
        Ctx.options = {}
        bad = AnalysisTarget("k", "il2cpp", paths, "unity", layout=("../out", "a"))
        self.assertIn("leaves its folder", cpp2il_inputs(bad, Ctx()))


if __name__ == "__main__":
    unittest.main()
