"""Find the pak AES-256 key embedded in the game's own executable (read-only).

Scans for the usual UE4 key-setter instruction patterns, then validates each
candidate by decrypting a pak index and checking for a sane mount point.

Usage: python scripts/find_aes.py <exe> <pak>
"""
import re
import struct
import sys

from Crypto.Cipher import AES

from .pakinfo import read_footer  # noqa: E402  (vendored from music-manager/scripts)

PATTERNS = [
    # mov dword ptr [rcx+off], imm32  x8
    rb"\xC7\x01(.{4})\xC7\x41\x04(.{4})\xC7\x41\x08(.{4})\xC7\x41\x0C(.{4})"
    rb"\xC7\x41\x10(.{4})\xC7\x41\x14(.{4})\xC7\x41\x18(.{4})\xC7\x41\x1C(.{4})",
    # mov dword ptr [rbp+disp8], imm32  x8 (consecutive disp)
    rb"\xC7\x45(.)(.{4})\xC7\x45(.)(.{4})\xC7\x45(.)(.{4})\xC7\x45(.)(.{4})"
    rb"\xC7\x45(.)(.{4})\xC7\x45(.)(.{4})\xC7\x45(.)(.{4})\xC7\x45(.)(.{4})",
]


# one "mov dword ptr [reg+disp], imm32" with optional REX, any base reg / disp size
MOV = (rb"(?:[\x40-\x4F])?\xC7"
       rb"(?:[\x40-\x47](?<!\x44)(.)|\x44\x24(.)|[\x00-\x07](?<![\x04\x05])()|"
       rb"[\x80-\x87](?<!\x84)(.{4})|\x84\x24(.{4}))(.{4})")
RUN = re.compile(rb"(?:" + MOV + rb"(?:.{0,8}?)){8}", re.S)
ONE = re.compile(MOV, re.S)


def candidates(data):
    for m in re.finditer(PATTERNS[0], data, re.S):
        yield b"".join(m.groups())
    for m in re.finditer(PATTERNS[1], data, re.S):
        g = m.groups()
        parts = sorted(((g[i][0] if g[i][0] < 128 else g[i][0] - 256), g[i + 1])
                       for i in range(0, 16, 2))
        yield b"".join(p[1] for p in parts)
    # generic: any 8 movs close together; try instruction order and disp order
    for m in RUN.finditer(data):
        movs = []
        for mm in ONE.finditer(m.group(0)):
            d8a, d8b, d0, d32a, d32b, imm = mm.groups()
            if d8a is not None or d8b is not None:
                d = (d8a or d8b)[0]
                d = d - 256 if d > 127 else d
            elif d0 is not None:
                d = 0
            else:
                d = struct.unpack("<i", d32a or d32b)[0]
            movs.append((d, imm))
        for i in range(0, max(1, len(movs) - 7)):
            win = movs[i:i + 8]
            if len(win) < 8:
                continue
            yield b"".join(x[1] for x in win)
            yield b"".join(x[1] for x in sorted(win, key=lambda t: t[0]))


def brute(data, block):
    """Try every 4-byte-aligned 32-byte window (slow fallback)."""
    dec_ok = valid
    for off in range(0, len(data) - 32, 4):
        k = data[off:off + 32]
        if k.count(0) > 8:
            continue
        if dec_ok(k, block):
            return k, off
    return None, None


def valid(key, block):
    dec = AES.new(key, AES.MODE_ECB).decrypt(block)
    n = struct.unpack("<i", dec[:4])[0]
    return 0 < n < 256 and dec[4:13] == b"../../../"


def main():
    exe, pak = sys.argv[1], sys.argv[2]
    with open(pak, "rb") as f:
        ft = read_footer(f)
        f.seek(ft["index_offset"])
        block = f.read(16)
    data = open(exe, "rb").read()
    seen = set()
    for k in candidates(data):
        if k in seen:
            continue
        seen.add(k)
        if valid(k, block):
            print("FOUND 0x" + k.hex().upper())
            return
    print("no valid key among %d pattern candidates" % len(seen))
    if "--brute" in sys.argv:
        k, off = brute(data, block)
        if k:
            print("FOUND 0x%s (raw at file offset 0x%X)" % (k.hex().upper(), off))
            return
        print("brute force: nothing")
    sys.exit(1)


if __name__ == "__main__":
    main()
