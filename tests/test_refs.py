"""From words to the instruction (doc 6.10, core/refs.py): the strings that hold the words, the
code that refers to them by address, and the constants in the instructions beside it as patch
set entries. The executables here are built by hand, a few instructions each."""

from __future__ import annotations

import io
import json
import random
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helpers import tree_hashes
from viwo import cli_refs
from viwo.contracts import ViwoError
from viwo.core import refs, refs_code
from viwo.core.refs_code import Ask
from viwo.core.refs_image import Image, Section, layout

BASE = 0x140000000
CODE = bytes.fromhex(
    "4883ec28"  # 1000 sub rsp, 0x28
    "ba14000000"  # 1004 mov edx, 0x14
    "488d0d00100000"  # 1009 lea rcx, [rip + 0x1000] -> 2010, the string
    "83f814"  # 1010 cmp eax, 0x14
    "e800000000"  # 1013 call
    "4883c428"  # 1018 add rsp, 0x28
    "c3"  # 101c ret
    "cccccc"
    "488b05d9100000"  # 1020 mov rax, [rip + 0x10d9] -> 2100, a pointer to the string
    "b907000000"  # 1027 mov ecx, 7
    "c3"  # 102c ret
    "cccccc"
    "833d4911000014"  # 1030 cmp dword ptr [rip + 0x1149], 0x14 -> 2180, a global
    "c3"  # 1037 ret
)
FUNCTIONS = ((0x1000, 0x101D), (0x1020, 0x102D), (0x1030, 0x1038))
HAS_CAPSTONE = refs_code.engine(Image("PE", "x64", 64, ())) is not None


def pe64(code: bytes = CODE, functions=FUNCTIONS) -> bytes:
    """A PE32+ with .text (0x1000), .rdata (0x2000) and .pdata (0x3000), 0x200 bytes each."""
    head = bytearray(0x400)
    head[:2], head[0x3C:0x40] = b"MZ", struct.pack("<I", 0x40)
    head[0x40:0x58] = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 3, 0, 0, 0, 240, 0x22)
    struct.pack_into("<H", head, 0x58, 0x20B)
    struct.pack_into("<Q", head, 0x58 + 24, BASE)
    struct.pack_into("<II", head, 0x58 + 112 + 8 * 3, 0x3000, 12 * len(functions))
    rows = ((b".text", 0x1000, 0x400, 0x60000020), (b".rdata", 0x2000, 0x600, 0x40000040))
    for i, (name, va, raw, flags) in enumerate((*rows, (b".pdata", 0x3000, 0x800, 0x40000040))):
        at = 0x58 + 240 + i * 40
        head[at : at + 8] = name.ljust(8, b"\0")
        struct.pack_into("<IIII", head, at + 8, 0x200, va, 0x200, raw)
        struct.pack_into("<I", head, at + 36, flags)
    data = bytearray(0x200)
    data[0x10:0x1F] = b"MaxConnections\0"
    wide = "Connection limit".encode("utf-16-le")
    data[0x40 : 0x40 + len(wide)] = wide
    struct.pack_into("<Q", data, 0x100, BASE + 0x2010)
    struct.pack_into("<I", data, 0x180, 20)
    pdata = b"".join(struct.pack("<III", a, b, 0) for a, b in functions)
    return bytes(head) + code.ljust(0x200, b"\xcc") + bytes(data) + pdata.ljust(0x200, b"\0")


def pe32() -> bytes:
    """A PE32 (x86): `push offset string; push 0x14; ret` after a few int3."""
    head = bytearray(0x400)
    head[:2], head[0x3C:0x40] = b"MZ", struct.pack("<I", 0x40)
    head[0x40:0x58] = b"PE\0\0" + struct.pack("<HHIIIHH", 0x14C, 2, 0, 0, 0, 224, 0x102)
    struct.pack_into("<H", head, 0x58, 0x10B)
    struct.pack_into("<I", head, 0x58 + 28, 0x400000)
    for i, (name, va, raw, flags) in enumerate(
        ((b".text", 0x1000, 0x400, 0x60000020), (b".rdata", 0x2000, 0x600, 0x40000040))
    ):
        at = 0x58 + 224 + i * 40
        head[at : at + 8] = name.ljust(8, b"\0")
        struct.pack_into("<IIII", head, at + 8, 0x200, va, 0x200, raw)
        struct.pack_into("<I", head, at + 36, flags)
    code = bytes.fromhex("cccccc68102040006a14c3")
    data = bytearray(0x200)
    data[0x10:0x1F] = b"MaxConnections\0"
    return bytes(head) + code.ljust(0x200, b"\xcc") + bytes(data)


def elf64(machine: int = 62) -> bytes:
    """An ELF64: code at 0x400100 (`mov edi, offset string; mov esi, 0x14; ret`), data at
    0x600200 with the string at 0x600210 and a pointer to it at 0x600240."""
    head = bytearray(0x100)
    head[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", head, 18, machine)
    struct.pack_into("<Q", head, 32, 64)
    struct.pack_into("<HH", head, 54, 56, 3)
    struct.pack_into("<IIQQQQ", head, 64, 1, 5, 0x100, 0x400100, 0, 0x100)
    struct.pack_into("<IIQQQQ", head, 120, 1, 4, 0x200, 0x600200, 0, 0x100)
    struct.pack_into("<IIQQQQ", head, 176, 2, 4, 0, 0, 0, 0)  # not a PT_LOAD: left out
    code = bytes.fromhex("bf10026000be14000000c3")
    data = bytearray(0x100)
    data[0x10:0x1F] = b"MaxConnections\0"
    struct.pack_into("<Q", data, 0x40, 0x600210)
    return bytes(head) + code.ljust(0x100, b"\x90") + bytes(data)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def file(self, data: bytes, name: str = "app.exe") -> Path:
        (self.root / "app").mkdir(exist_ok=True)
        (self.root / "app" / name).write_bytes(data)
        return self.root / "app" / name


class LayoutTests(unittest.TestCase):
    def test_a_pe_and_an_elf_say_where_their_bytes_load_and_which_are_code(self) -> None:
        image = layout(pe64())
        self.assertEqual((image.kind, image.arch, image.bits), ("PE", "x64", 64))
        self.assertEqual([(s.name, s.code) for s in image.sections][:2], [
            (".text", True), (".rdata", False)])  # fmt: skip
        self.assertEqual(image.va(0x610), BASE + 0x2010)
        self.assertEqual(image.offset(BASE + 0x2010), 0x610)
        self.assertEqual((image.va(0x10), image.offset(5)), (None, None))  # the headers
        self.assertEqual(image.function(BASE + 0x1009), (BASE + 0x1000, BASE + 0x101D))
        self.assertIsNone(image.function(BASE + 0x101E))  # between two functions
        self.assertIsNone(image.function(BASE + 0x500))  # before the first
        small = layout(pe32())
        self.assertEqual((small.arch, small.bits, small.starts), ("x86", 32, ()))
        self.assertEqual(small.va(0x610), 0x402010)
        linux = layout(elf64())
        self.assertEqual((linux.kind, linux.arch, len(linux.sections)), ("ELF", "x64", 2))
        self.assertEqual((linux.va(0x210), linux.sections[0].code), (0x600210, True))
        self.assertEqual(layout(elf64(0x1234)).arch, "machine 4660")
        old = bytearray(0x200)  # an ELF32: one loaded part of 0x40 bytes at 0x8048100
        old[:6] = b"\x7fELF\x01\x01"
        struct.pack_into("<H", old, 18, 3)
        struct.pack_into("<I", old, 28, 52)
        struct.pack_into("<HH", old, 42, 32, 1)
        struct.pack_into("<IIIIIII", old, 52, 1, 0x100, 0x8048100, 0, 0x40, 0x40, 5)
        image = layout(bytes(old))
        self.assertEqual((image.arch, image.bits, image.va(0x13F)), ("x86", 32, 0x804813F))
        self.assertIsNone(image.va(0x140))

    def test_what_is_no_image_has_no_layout(self) -> None:
        for junk in (b"", b"MZ", b"MZ" + bytes(0x80), b"\x7fELF\x02\x02" + bytes(64), b"text"):
            self.assertIsNone(layout(junk))
        self.assertIsNone(layout(b"\x7fELF\x02\x01" + bytes(20)))  # cut inside its header
        none = Image("PE", "x64", 64, (Section(".text", 0x1000, 0x400, 0x200, True),))
        self.assertIsNone(none.function(0x1000))
        no_table = bytearray(pe64())
        struct.pack_into("<II", no_table, 0x58 + 112 + 24, 0x9000, 24)  # points nowhere
        self.assertEqual(layout(bytes(no_table)).starts, ())


class SearchTests(Case):
    def test_displacements_are_found_exactly_as_a_scan_of_every_position_finds_them(self) -> None:
        rng = random.Random(7)
        size = 3 * refs.WINDOW + 1000
        for tail in (0, 1, 4):
            code = bytearray(rng.randrange(256) for _ in range(size))
            image = Image("PE", "x64", 64, (Section(".text", BASE + 0x1000, 0x400, size, True),))
            target = BASE + 0x1000 + rng.randrange(-(1 << 20), 1 << 24)
            edge = refs.WINDOW
            planted = [0, 5, edge - 9, edge - 1, 2 * edge - 2, 2 * edge + 77, size - 4]
            for at in planted:
                disp = target - (BASE + 0x1000 + at + 4 + tail)
                code[at : at + 4] = struct.pack("<i", disp)
            data = bytes(0x400) + bytes(code)
            slow = [
                0x400 + at
                for at in range(size - 3)
                if BASE + 0x1000 + at + 4 + tail + struct.unpack_from("<i", code, at)[0] == target
            ]
            self.assertEqual(sorted(refs._relative(data, image, target, tail)), slow)
            self.assertTrue(set(0x400 + at for at in planted) <= set(slow))

    def test_strings_are_found_in_both_encodings_at_their_first_byte(self) -> None:
        data = pe64()
        rows, cut = refs.strings(data, "connection")
        self.assertFalse(cut)
        whole = {r["offset"]: (r["encoding"], r["text"]) for r in rows if r["whole"]}
        self.assertEqual(whole[0x610], ("utf-8", "MaxConnections"))
        self.assertEqual(whole[0x640], ("utf-16-le", "Connection limit"))
        self.assertEqual(len(whole), 2)
        self.assertIn(0x613, [r["offset"] for r in rows])  # the words themselves, as a start
        many = b"\0".join(b"key%02d" % i for i in range(40))
        self.assertTrue(refs.strings(many, "key")[1])
        self.assertEqual(refs.strings("Größe 5\0".encode(), "5")[0][0]["text"], "Größe 5")
        with self.assertRaises(ViwoError):
            refs.strings(data, "")


@unittest.skipUnless(HAS_CAPSTONE, "capstone (the pinned disassembler) is not installed")
class FindTests(Case):
    def test_words_lead_to_the_instruction_and_the_constants_beside_it(self) -> None:
        file = self.file(pe64())
        before = tree_hashes(self.root)
        said: list[str] = []
        found = refs.find(
            file, {"text": "maxconnections"}, Ask(20, 100), lambda event: said.append(event.message)
        )
        self.assertEqual(tree_hashes(self.root), before)  # only read
        self.assertEqual((found["image"], found["references"]), ("PE x64", 3))
        self.assertEqual([u["text"] for u in found["unreferenced"]], [])
        (target,) = found["targets"]
        self.assertEqual((target["offset"], target["va"]), (0x610, BASE + 0x2010))
        lea, pointer, through = target["references"]
        self.assertEqual((lea["kind"], lea["instruction"]), ("code", "lea rcx, [rip + 0x1000]"))
        self.assertEqual((lea["va"], lea["offset"]), (BASE + 0x1009, 0x409))
        self.assertEqual(lea["function"], [BASE + 0x1000, BASE + 0x101D])
        self.assertEqual((pointer["kind"], pointer["offset"], pointer["section"]), (
            "pointer", 0x700, ".rdata"))  # fmt: skip
        self.assertEqual((through["via"], through["instruction"]), (
            0x700, "mov rax, qword ptr [rip + 0x10d9]"))  # fmt: skip
        self.assertEqual(through["constants"], [])  # its 7 is not 20
        near, far = lea["constants"]
        self.assertEqual((near["distance"], near["instruction"], near["value"]), (
            -1, "mov edx, 0x14", 20))  # fmt: skip
        self.assertEqual(near["patch"], {
            "file": "app.exe", "offset": "0x405", "original": "14 00 00 00",
            "patched": "64 00 00 00"})  # fmt: skip
        self.assertEqual(near["signature"]["pattern"].split()[:5], ["BA", "14", "00", "00", "00"])
        self.assertEqual(near["signature"]["at"], 1)
        self.assertEqual(
            (far["distance"], far["instruction"], far["size"]), (1, "cmp eax, 0x14", 1)
        )
        self.assertEqual((far["patch"]["offset"], far["patch"]["patched"]), ("0x412", "64"))
        self.assertTrue(any("1 string(s) hold" in line for line in said), said)

    def test_a_value_too_large_for_the_instruction_is_said_not_written(self) -> None:
        file = self.file(pe64())
        (target,) = refs.find(file, {"text": "MaxConnections"}, Ask(20, 128))["targets"]
        near, far = target["references"][0]["constants"]
        self.assertEqual((near["fits"], near["patch"]["patched"]), (True, "80 00 00 00"))
        self.assertFalse(far["fits"])
        self.assertIn("128 does not fit: this instruction holds -128..127 in 1 byte", far["why"])
        self.assertNotIn("patched", far["patch"])
        (target,) = refs.find(file, {"text": "MaxConnections"}, Ask(None, -1, 2))["targets"]
        rows = target["references"][0]["constants"]
        self.assertEqual([r["distance"] for r in rows], [-1, 1, -2])  # nearest first
        self.assertEqual(rows[2]["instruction"], "sub rsp, 0x28")
        self.assertEqual([r["patch"]["patched"] for r in rows], ["ff ff ff ff", "ff", "ff"])
        with self.assertRaises(ViwoError):
            Ask(window=0)

    def test_an_offset_is_followed_to_the_code_that_reads_it(self) -> None:
        file = self.file(pe64())
        found = refs.find(file, {"at": 0x780}, Ask(20, 64))  # the global at 0x140002180
        (ref,) = found["targets"][0]["references"]
        self.assertEqual(ref["instruction"], "cmp dword ptr [rip + 0x1149], 0x14")
        self.assertEqual(ref["constants"][0]["patch"], {
            "file": "app.exe", "offset": "0x436", "original": "14", "patched": "40"})  # fmt: skip
        outside = refs.find(file, {"at": 0x20})
        self.assertEqual(outside["targets"], [])
        self.assertIn("is in no loaded part of the file", outside["warnings"][0])

    def test_a_string_nothing_refers_to_is_listed_with_the_reason(self) -> None:
        found = refs.find(self.file(pe64()), {"text": "Connection limit"})
        self.assertEqual(found["targets"], [])
        self.assertEqual([u["text"] for u in found["unreferenced"]], ["Connection limit"])
        self.assertIn("nothing refers to them by address", found["warnings"][0])

    def test_the_nearest_constants_are_kept_and_the_rest_counted(self) -> None:
        body = bytes.fromhex("b901000000") * 20 + bytes.fromhex("488d0d00000000")
        at = len(body)  # the lea ends here: its target is the string at 0x2010
        body = body[:-4] + struct.pack("<i", 0x2010 - (0x1000 + at)) + bytes.fromhex("c3")
        file = self.file(pe64(body, ((0x1000, 0x1000 + len(body)),)))
        found = refs.find(file, {"text": "MaxConnections"}, Ask(window=40))
        ref = found["targets"][0]["references"][0]
        self.assertEqual((len(ref["constants"]), ref["moreConstants"]), (refs.NEAREST, 8))
        self.assertIn("... 8 more constant(s): give --value to pick", cli_refs.text(found))
        found = refs.find(file, {"text": "MaxConnections"}, Ask(1))  # a value: none is cut
        ref = found["targets"][0]["references"][0]
        self.assertEqual((len(ref["constants"]), "moreConstants" in ref), (20, False))
        self.assertIn(f"signatures for the first {refs.SIGNED} of 20", found["warnings"][0])
        self.assertNotIn("signature", ref["constants"][-1])
        with mock.patch.object(refs_code, "signature", side_effect=ViwoError("failed", "none")):
            found = refs.find(file, {"text": "MaxConnections"}, Ask(1))
        row = found["targets"][0]["references"][0]["constants"][0]
        self.assertEqual(row["signature"], {"error": "none"})
        self.assertNotIn("sig ", cli_refs.text(found))

    def test_x86_and_elf_code_without_a_function_list(self) -> None:
        found = refs.find(self.file(pe32()), {"text": "MaxConnections"}, Ask(20, 30))
        (ref,) = found["targets"][0]["references"]
        self.assertEqual((found["image"], ref["instruction"]), ("PE x86", "push 0x402010"))
        self.assertEqual((ref["function"], ref["constants"][0]["instruction"]), (None, "push 0x14"))
        self.assertEqual(ref["constants"][0]["patch"]["patched"], "1e")
        found = refs.find(self.file(elf64(), "app"), {"text": "MaxConnections"}, Ask(20))
        code, pointer = found["targets"][0]["references"]
        self.assertEqual((code["instruction"], pointer["kind"]), ("mov edi, 0x600210", "pointer"))
        self.assertEqual(code["constants"][0]["instruction"], "mov esi, 0x14")

    def test_bytes_that_only_look_like_a_reference(self) -> None:
        data = bytearray(pe64())
        struct.pack_into("<i", data, 0x440, 0x2010 - (0x1040 + 4))  # in the padding, no code
        data[0x450:0x454] = struct.pack("<I", 0x600210)
        (target,) = refs.find(self.file(bytes(data)), {"text": "MaxConnections"})["targets"]
        unread = [r for r in target["references"] if "unread" in r]
        self.assertEqual([(r["offset"], r["kind"]) for r in unread], [(0x440, "code")])
        linux = bytearray(elf64())
        linux[0x180:0x184] = struct.pack("<I", 0x600210)  # the address's 4 bytes among nops
        (target,) = refs.find(self.file(bytes(linux), "app"), {"text": "MaxConnections"})["targets"]
        self.assertEqual(len(target["references"]), 2)  # that chance match is dropped


class LimitTests(Case):
    def test_code_that_is_not_read_is_said(self) -> None:
        found = refs.find(self.file(elf64(183), "lib.so"), {"text": "MaxConnections"})
        self.assertIn("arm64 code is not read", found["warnings"][0])
        self.assertEqual([r["kind"] for r in found["targets"][0]["references"]], ["pointer"])
        with mock.patch.object(refs_code, "engine", return_value=None):
            found = refs.find(self.file(pe64()), {"text": "MaxConnections"}, Ask(20))
        self.assertIn("capstone is not installed", found["warnings"][0])
        first = found["targets"][0]["references"][0]
        self.assertEqual((first["kind"], first["offset"]), ("code", 0x40C))
        self.assertNotIn("instruction", first)
        with mock.patch.dict("sys.modules", {"capstone": None}):
            self.assertIsNone(refs_code.engine(Image("PE", "x64", 64, ())))

    def test_what_cannot_be_read_as_an_executable_is_refused(self) -> None:
        with self.assertRaises(ViwoError) as err:
            refs.find(self.file(b"just text", "notes.txt"), {"text": "x"})
        self.assertEqual(err.exception.code, "invalid_request")
        for gone in (self.root / "nope.exe", self.file(b"", "empty.exe"), self.root):
            with self.assertRaises(ViwoError) as err:
                refs.find(gone, {"text": "x"})
            self.assertEqual(err.exception.code, "not_found")

    def test_too_many_references_are_cut_and_said(self) -> None:
        data = bytearray(pe64())
        for i in range(refs.REFS + 5):
            struct.pack_into("<Q", data, 0x840 + 8 * i, BASE + 0x2010)
        with mock.patch.object(refs, "FOLLOWED", 0):
            found = refs.find(self.file(bytes(data)), {"text": "MaxConnections"})
        self.assertEqual(found["references"], refs.REFS)
        self.assertTrue(any("the first 50" in w for w in found["warnings"]), found["warnings"])
        data = bytearray(pe64())
        data[0x680:0x6F8] = b"key\0" * 30
        found = refs.find(self.file(bytes(data)), {"text": "key"})
        self.assertIn(f"the words occur more than {refs.STRINGS} times", found["warnings"][0])
        self.assertEqual(len(found["unreferenced"]), refs.STRINGS)


@unittest.skipUnless(HAS_CAPSTONE, "capstone (the pinned disassembler) is not installed")
class SurfaceTests(Case):
    def test_cli(self) -> None:
        from viwo.cli import main

        def run(*argv: str) -> tuple[int, str]:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["--quiet", "refs", *argv])
            return code, out.getvalue()

        file, ws = self.file(pe64()), self.root / "ws"
        code, text = run(str(file), "--text", "MaxConnections", "--value", "0x14", "--to", "128")
        self.assertEqual(code, 0)
        self.assertIn('"MaxConnections" @ 0x610 va 0x140002010', text)
        self.assertIn("code .text 0x140001009: lea rcx, [rip + 0x1000]", text)
        self.assertIn("  -1  mov edx, 0x14  = 20", text)
        self.assertIn(
            '"offset": "0x405", "original": "14 00 00 00", "patched": "80 00 00 00"', text
        )
        self.assertIn("! 128 does not fit", text)
        self.assertIn("(through the pointer @ 0x700)", text)
        self.assertIn("pointer .rdata 0x140002100: a stored address", text)
        self.assertIn("3 reference(s), 2 constant(s) in PE x64 app.exe", text)
        code, text = run(str(file), "--at", "0x780", "--workspace", str(ws))
        saved = next((ws / ".search").glob("*-refs.json"))
        self.assertIn(f"Saved: {saved}", text)
        self.assertEqual(json.loads(saved.read_text())["asked"]["at"], 0x780)
        self.assertIn("nothing refers to it by address", run(str(file), "--text", "limit")[1])
        self.assertEqual(run(str(file), "--text", "x", "--value", "many")[0], 2)
        self.assertEqual(run(str(self.root / "nope"), "--text", "x")[0], 1)

    def test_api(self) -> None:
        from viwo.api.handlers_refs import references

        file, ws = self.file(pe64()), self.root / "ws"
        app = SimpleNamespace(workspace=ws)
        body = {"target": str(file.parent), "file": "app.exe", "text": "MaxConnections"}
        got = references(app, {**body, "value": "20", "to": "64", "window": "3"})
        self.assertTrue(got["success"], got)
        self.assertEqual(got["targets"][0]["references"][0]["constants"][0]["patch"]["patched"], (
            "40 00 00 00"))  # fmt: skip
        self.assertTrue(Path(got["saved"]).is_file())
        self.assertEqual(references(app, {"target": str(file), "at": "0x780"})["references"], 1)
        self.assertFalse(references(app, {"target": str(self.root / "nope")})["success"])
        self.assertFalse(references(app, {})["success"])
        self.assertFalse(references(app, {**body, "value": "x"})["success"])
        self.assertFalse(references(app, {"target": str(file), "text": ""})["success"])
        other = self.root / "other"
        other.mkdir()
        (other / "theirs.txt").write_text("x")
        got = references(SimpleNamespace(workspace=other), body)
        self.assertIn("the results are not saved", got["warnings"][0])
        self.assertNotIn("saved", got)


if __name__ == "__main__":
    unittest.main()
