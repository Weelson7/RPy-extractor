"""The architecture an ELF image is built for, from its first 20 bytes (doc 6.1, the `arch` hint
of a native target): the Android ABI names for the four machines Android ships, `elf-<machine>`
for another. Below core and beside the plugins (doc 17 layer rule): the android and unity
plugins both name the ABI of an APK's native libraries with it."""

import struct

MAGIC = b"\x7fELF"
# (ELF class: 1 = 32-bit, 2 = 64-bit; e_machine) -> Android ABI, in Android's preference order
ANDROID_ABIS = {(2, 183): "arm64-v8a", (1, 40): "armeabi-v7a", (2, 62): "x86_64", (1, 3): "x86"}
ORDER = tuple(ANDROID_ABIS.values())


def elf_abi(head: bytes) -> str:
    """The ABI of an ELF image's head, "" when it is no ELF (or too short to tell)."""
    if len(head) < 20 or not head.startswith(MAGIC):
        return ""
    order = ">" if head[5] == 2 else "<"  # EI_DATA: 2 = big-endian
    machine = struct.unpack_from(f"{order}H", head, 18)[0]
    return ANDROID_ABIS.get((head[4], machine), f"elf-{machine}")


def abi_rank(abi: str) -> int:
    """Android's preference order first (arm64-v8a ...), any other machine after."""
    return ORDER.index(abi) if abi in ORDER else len(ORDER)
