"""L3: dex/apk/jar/class to Java source (doc 6.1, 6.2 `analysis.jvm`): the android and java
plugins' targets, jadx run through `analyze()` with a fake jadx (whole, partial, failed), its
lines relayed (errors said, stack frames left out), and the pin's command line. A real jadx
run is `RealJadxTests` (VIWO_L5=1)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.android_build import apk_members, zip_of
from tests.helpers import cleanup, runtime, tree_hashes
from tests.test_analysis import script
from viwo.contracts import ViwoError
from viwo.contracts.analysis import KINDS, AnalysisTarget
from viwo.contracts.types import ProcessResult
from viwo.core import thirdparty
from viwo.core.analysis import AnalysisRequest, analyze, jvm, slot_for, targets_for
from viwo.plugins.java import MAX_CLASSES

DEX = b"dex\n035\0" + bytes(64)
CLASS = b"\xca\xfe\xba\xbe\0\0\0\x34" + bytes(16)
# reads every input (a folder is read whole, as jadx does) and acts on what they hold
FAKE_JADX = """#!{python}
import sys
from pathlib import Path
args = sys.argv[1:]
assert args[:3] == ["--log-level", "error", "--no-res"], args
at = args.index("--output-dir")
out, given = Path(args[at + 1]), [Path(a) for a in args[at + 2:]]
files = [f for g in given for f in (sorted(g.iterdir()) if g.is_dir() else [g])]
data = b"".join(f.read_bytes() for f in files)
print("INFO  - progress: 0 of %d (0%%)" % len(files))
print("                ")
if b"BROKEN" in data:
    print("ERROR - File open error: " + str(files[0]))
    print("java.lang.ArrayIndexOutOfBoundsException: Index 112 out of bounds for length 108")
    print("\\tat jadx.plugins.input.dex.utils.DataReader.readU4(DataReader.java:6)")
    print("ERROR - Load failed! No classes for decompile!")
    sys.exit(2)
if b"EMPTY" in data:
    sys.exit(0)
src = out / "sources" / "demo"
src.mkdir(parents=True)
for n, f in enumerate(files):
    (src / ("C%d.java" % n)).write_text('class C%d { String s = "wormhole"; }' % n)
if b"PARTIAL" in data:
    for i in range(45):
        print("ERROR - NullPointerException in pass: X in method: demo.C0.m%d():void" % i)
    print("ERROR - finished with errors, count: 45")
    sys.exit(3)
if b"EXITS" in data:
    sys.exit(1)
"""


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def android_game(root: Path) -> Path:
    """An unpacked APK, a workspace-like dex group, an APK, a resources-only split, junk."""
    game = root / "android"
    write(game / "app" / "AndroidManifest.xml", apk_members()["AndroidManifest.xml"])
    write(game / "app" / "classes.dex", DEX)
    write(game / "app" / "classes2.dex", DEX + b"PARTIAL")
    write(game / "dex" / "classes.dex", DEX)
    write(game / "dex" / "notdex.dex", b"text")
    write(game / ".trash" / "items" / "classes.dex", DEX)
    write(game / "game.apk", zip_of(apk_members()))
    split = {k: v for k, v in apk_members().items() if k != "classes.dex"}
    write(game / "split_config.apk", zip_of(split))
    write(game / "broken.apk", b"PK\x03\x04 not a zip")
    write(game / "plain.apk", zip_of({"classes.dex": DEX}))  # a zip, but no manifest
    write(game / "top.dex", DEX)
    return game


def java_game(root: Path) -> Path:
    game = root / "java"
    write(game / "game.jar", zip_of({"demo/Main.class": CLASS}))
    write(game / "web.war", zip_of({"WEB-INF/classes/a.class": CLASS}))
    write(game / "fake.jar", b"not a zip")
    write(game / "classes" / "demo" / "Main.class", CLASS)
    write(game / "classes" / "other" / "Main.class", CLASS)
    write(game / "classes" / "junk.class", b"text")
    write(game / ".analysis" / "x" / "Old.class", CLASS)
    return game


class TargetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rt = runtime(self.root, "[plugins]\nandroid = on\njava = on\n")

    def tearDown(self) -> None:
        cleanup(self._tmp, 30)

    def test_one_kind_and_its_slot(self) -> None:
        self.assertIn("jvm_bytecode", KINDS)
        self.assertEqual(slot_for("jvm_bytecode"), "analysis.jvm")
        self.assertEqual(self.rt.slots["analysis.jvm"].default_main, "jadx")

    def test_android_proposes_dex_by_folder_and_apks_with_code(self) -> None:
        game = android_game(self.root)
        found = {t.key: t for t in targets_for(self.rt, game) if t.owner == "android"}
        self.assertEqual(set(found), {"dex", "app-dex", "dex-dex", "game-apk"})
        self.assertEqual([p.name for p in found["app-dex"].paths], ["classes.dex", "classes2.dex"])
        self.assertEqual(found["app-dex"].label, "2 dex file(s) in app/")
        self.assertEqual([p.name for p in found["dex-dex"].paths], ["classes.dex"])
        self.assertEqual(found["dex"].label, "1 dex file(s) in the folder")
        self.assertEqual(found["game-apk"].paths, (game / "game.apk",))
        self.assertEqual({t.kind for t in found.values()}, {"jvm_bytecode"})

    def test_java_proposes_each_archive_and_the_loose_classes(self) -> None:
        game = java_game(self.root)
        found = {t.key: t for t in targets_for(self.rt, game) if t.owner == "java"}
        self.assertEqual(set(found), {"game-jar", "web-war", "java-classes"})
        self.assertEqual(len(found["java-classes"].paths), 2)  # junk and the dot folder left out
        self.assertEqual(found["java-classes"].label, "2 class file(s)")
        with mock.patch("viwo.plugins.java.MAX_CLASSES", 1):
            classes = next(t for t in targets_for(self.rt, game) if t.key == "java-classes")
        self.assertEqual(len(classes.paths), 1)
        self.assertEqual(classes.label, "the first 1 of 2 class files (the rest left out)")
        self.assertGreater(MAX_CLASSES, 1000)
        from viwo.core.pipeline.probe import FolderProbe
        from viwo.plugins.java import JavaPlugin

        write(game / "jre" / "bin" / "java.exe", b"MZ")
        self.assertIn("Java runtime", JavaPlugin().detect(FolderProbe(game)).evidence)
        self.assertEqual(JavaPlugin().pack_slot("unarchive.zip"), "")


class _Fake(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        jadx = script(self.root / "jadx", "jadx", FAKE_JADX.replace("{python}", sys.executable))
        java = script(
            self.root / "jdk" / "bin", "java", "#!{python}\n".format(python=sys.executable)
        )
        ini = "[startup]\nfeatures = extraction, analysis\n[plugins]\nandroid = on\njava = on\n"
        self.rt = runtime(self.root, ini + f"[tools]\njdk = {java}\njadx = {jadx}\n")
        self.ws = self.root / "ws"

    def tearDown(self) -> None:
        cleanup(self._tmp, 30)

    def run_key(self, game: Path, key: str) -> tuple[dict, list]:
        events: list = []
        return analyze(self.rt, AnalysisRequest(game, self.ws, key), events.append), events


class AnalyzeTests(_Fake):
    def test_a_jar_comes_out_as_java_with_its_index(self) -> None:
        game = java_game(self.root)
        before = tree_hashes(game)
        report, events = self.run_key(game, "game-jar")
        out = self.ws / ".analysis" / "jadx" / "game-jar"
        self.assertEqual((report["backend"], report["artifacts"]), ("jadx", ["classes.txt"]))
        self.assertEqual((out / "classes.txt").read_text(encoding="utf-8"), "demo/C0.java\n")
        self.assertIn("wormhole", (out / "sources" / "demo" / "C0.java").read_text())
        self.assertRegex(
            report["notes"][0], r"^1 classes as Java source from 1 input\(s\) in \d+ s$"
        )
        said = [e.message for e in events]
        self.assertIn("jadx: decompiling 1 file(s) (game.jar) to Java", said)
        self.assertIn("INFO  - progress: 0 of 1 (0%)", said)
        self.assertFalse([m for m in said if not m.strip()])  # the progress blank-out left out
        record = json.loads((out / "record.json").read_text())
        self.assertEqual(record["target"]["kind"], "jvm_bytecode")
        self.assertEqual(tree_hashes(game), before)

    def test_errors_make_a_partial_result_said_with_jadx_count(self) -> None:
        game = android_game(self.root)
        report, events = self.run_key(game, "app-dex")  # classes2.dex says PARTIAL
        self.assertEqual(len(report["notes"]), 3, report["notes"])
        self.assertTrue(report["notes"][0].startswith("2 classes as Java source from 2 input(s)"))
        self.assertEqual(report["notes"][1], "5 more jadx error line(s) not shown in the log")
        self.assertTrue(report["notes"][2].startswith("partial: jadx finished with 45 error(s)"))
        warned = [e.message for e in events if e.level == "warn"]
        self.assertEqual(len([m for m in warned if "NullPointerException" in m]), 40)
        self.assertIn("ERROR - finished with errors, count: 45", warned)
        self.assertIn(report["notes"][2], warned)

    def test_a_nonzero_exit_without_errors_is_partial_too(self) -> None:
        game = write(self.root / "g" / "a.jar", zip_of({"EXITS": b"x"})).parent
        report, _ = self.run_key(game, "a-jar")
        self.assertIn("partial: jadx finished with exit code 1", report["notes"][-1])

    def test_nothing_decompiled_is_a_failure_with_jadx_words(self) -> None:
        game = write(self.root / "g" / "classes.dex", DEX + b"BROKEN").parent
        with self.assertRaises(ViwoError) as err:
            self.run_key(game, "dex")
        self.assertEqual(err.exception.code, "failed")
        self.assertTrue(err.exception.message.startswith("jadx produced no Java source: ERROR"))
        self.assertIn("Index 112 out of bounds", err.exception.message)
        self.assertTrue(err.exception.message.endswith("Load failed! No classes for decompile!"))
        self.assertNotIn("DataReader", err.exception.message)  # stack frames left out
        game = write(self.root / "h" / "classes.dex", DEX + b"EMPTY").parent
        with self.assertRaises(ViwoError) as err:  # silent jadx: its output's tail is said
            self.run_key(game, "dex")
        self.assertIn("progress: 0 of 1", err.exception.message)

    def test_without_jadx_the_slot_is_unbound_with_the_install_hint(self) -> None:
        (self.root / "bare").mkdir()
        rt = runtime(self.root / "bare", "[startup]\nfeatures = analysis\n[plugins]\njava = on\n")
        binding = rt.bindings["analysis.jvm"]
        if binding.bound:  # a jadx on this machine's PATH: nothing to show here
            self.skipTest("jadx found on this machine")
        game = java_game(self.root)
        with self.assertRaises(ViwoError) as err:
            analyze(rt, AnalysisRequest(game, self.ws, "game-jar"))
        self.assertEqual(err.exception.code, "unavailable")


class UnitTests(unittest.TestCase):
    def target(self, *names: str) -> AnalysisTarget:
        return AnalysisTarget("k", "jvm_bytecode", tuple(Path(n) for n in names), "user")

    def test_inputs_one_folder_or_each_file(self) -> None:
        self.assertEqual(jvm.given(self.target("a/x.dex")), [str(Path("a/x.dex"))])
        self.assertEqual(jvm.given(self.target("a/x.dex", "a/y.dex")), [str(Path("a"))])
        two = self.target("a/x.dex", "b/y.dex")
        self.assertEqual(jvm.given(two), [str(Path("a/x.dex")), str(Path("b/y.dex"))])
        many = self.target(*(f"c{i}.class" for i in range(5)))
        self.assertEqual(jvm._inputs(many), "c0.class, c1.class, c2.class and 2 more")

    def test_unavailable_and_timed_out(self) -> None:
        logs: list = []
        tool = SimpleNamespace(argv_prefix=("jadx",))
        ctx = SimpleNamespace(
            os=SimpleNamespace(tools=SimpleNamespace(locate=lambda spec: None)),
            staging=Path(tempfile.mkdtemp()),
            log=lambda *a, **k: logs.append(a),
        )
        self.addCleanup(shutil.rmtree, ctx.staging, True)
        out = jvm.Jadx().analyze(self.target("x.jar"), ctx)
        self.assertEqual((out.kind.value, out.error), ("unavailable", jvm.JADX.hint))
        ctx.os.tools.locate = lambda spec: tool
        with mock.patch.object(jvm, "java_env", return_value=None):
            out = jvm.Jadx().analyze(self.target("x.jar"), ctx)
        self.assertEqual(out.kind.value, "unavailable")
        self.assertIn("JDK", out.error)
        late = ProcessResult(-9, "", "", timed_out=True)
        with (
            mock.patch.object(jvm, "java_env", return_value={}),
            mock.patch.object(jvm, "run_tool", return_value=late),
        ):
            out = jvm.Jadx().analyze(self.target("x.jar"), ctx)
        self.assertEqual(
            (out.kind.value, out.error), ("failed", "the analyzer timed out or was cancelled")
        )

    def test_the_pin_runs_the_jar_on_the_pinned_jdk_like_its_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            jdk = thirdparty.spec_of("jdk")["find"]
            write(home / "third_party" / "jdk" / "jdk-25" / jdk, b"")
            jar = write(home / "third_party" / "jadx" / "lib" / "jadx-1.5.7-all.jar", b"PK")
            argv = thirdparty.tool_argv("jadx", home)
            self.assertEqual(argv[0], str(home / "third_party" / "jdk" / "jdk-25" / jdk))
            self.assertEqual(argv[-3:], ("-cp", str(jar), "jadx.cli.JadxCLI"))
            self.assertIn("-XX:MaxRAMPercentage=70.0", argv)
            self.assertEqual(thirdparty.spec_of("jadx")["needs"], ["jdk"])
            self.assertTrue(thirdparty.on_demand("jadx"))  # never by the startup preflight

    def test_turning_analysis_on_installs_it_and_system_lists_it(self) -> None:
        from viwo.core import preflight

        with tempfile.TemporaryDirectory() as tmp:
            rt = runtime(Path(tmp), "[startup]\nfeatures = analysis\n")
            row = {i["id"]: i for i in rt.dependency_report()}["jadx"]
            self.assertTrue(row["installable"] and row["onDemand"])
            self.assertIn("analysis.jvm", row["uses"])
            if not row["available"]:
                self.assertIn("jadx", preflight.feature_tools(rt, "analysis"))


@unittest.skipUnless(os.environ.get("VIWO_L5") == "1", "real jadx and JDK (VIWO_L5=1)")
class RealJadxTests(unittest.TestCase):
    """A two-class program compiled by the JDK's javac, jarred, and decompiled by the pinned
    jadx through `analyze()`: the source names both classes and keeps a string literal. The
    tools come from third_party/ (`viwo install jadx`) or VIWO_JADX and VIWO_JDK."""

    def test_a_compiled_program_comes_back_as_its_source(self) -> None:
        home = Path(__file__).resolve().parents[1]
        jadx = thirdparty.tool_argv("jadx", home)
        java = os.environ.get("VIWO_JDK") or (jadx[0] if jadx else "")
        javac = Path(java).with_name("javac" + Path(java).suffix)
        if not javac.is_file() or not (jadx or os.environ.get("VIWO_JADX")):
            self.skipTest("no pinned jadx and JDK (viwo install jadx, or VIWO_JADX and VIWO_JDK)")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src" / "demo"
            src.mkdir(parents=True)
            (src / "Greeter.java").write_text(
                'package demo; public class Greeter { public String greet() { return "Hello '
                'from the wormhole"; } }'
            )
            (src / "Main.java").write_text(
                "package demo; public class Main { public static void main(String[] a) "
                "{ System.out.println(new Greeter().greet()); } }"
            )
            classes = root / "classes"
            javac_argv = [str(javac), "-d", str(classes), *map(str, src.glob("*.java"))]
            subprocess.run(javac_argv, check=True, capture_output=True)
            game = root / "game"
            shutil.make_archive(str(game / "demo"), "zip", classes)
            (game / "demo.zip").rename(game / "demo.jar")
            command = " ".join(f'"{part}"' for part in jadx) if jadx else os.environ["VIWO_JADX"]
            ini = "[startup]\nfeatures = analysis\n[plugins]\njava = on\n"
            (root / "rt").mkdir()
            rt = runtime(root / "rt", ini + f"[tools]\njdk = {java}\njadx = {command}\n")
            report = analyze(rt, AnalysisRequest(game, root / "ws", "demo-jar"))
            out = Path(report["outputDir"]) / "sources" / "demo"
            self.assertIn("class Main", (out / "Main.java").read_text(encoding="utf-8"))
            self.assertIn("Hello from the wormhole", (out / "Greeter.java").read_text("utf-8"))
            self.assertTrue(report["notes"][0].startswith("2 classes as Java source"))


if __name__ == "__main__":
    unittest.main()
