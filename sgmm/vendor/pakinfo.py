"""Read-only UE4 .pak inspector (footer, index, file listing, raw extraction).

Supports pak versions 8-11 (UE 4.22-4.27). Never writes to the pak.

Usage:
  python scripts/pakinfo.py footer <pak>
  python scripts/pakinfo.py list   <pak> [--filter REGEX]
  python scripts/pakinfo.py extract <pak> <outdir> [--filter REGEX]
"""
import argparse
import os
import re
import struct
import sys
import zlib

try:
    from Crypto.Cipher import AES
except ImportError:  # only needed for encrypted paks
    AES = None

KEY = None


def decrypt(buf):
    if KEY is None:
        raise RuntimeError("encrypted data; pass --key or set config/aes_key.txt")
    pad = (-len(buf)) % 16
    return AES.new(KEY, AES.MODE_ECB).decrypt(buf + b"\0" * pad)


def read_maybe_enc(f, off, size, enc):
    f.seek(off)
    if not enc:
        return f.read(size)
    return decrypt(f.read((size + 15) // 16 * 16))[:size]

MAGIC = 0x5A6F12E1


class Reader:
    def __init__(self, data, pos=0):
        self.d = data
        self.p = pos

    def take(self, n):
        b = self.d[self.p:self.p + n]
        if len(b) != n:
            raise EOFError("read past end")
        self.p += n
        return b

    def u8(self):
        return self.take(1)[0]

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def u64(self):
        return struct.unpack("<Q", self.take(8))[0]

    def i64(self):
        return struct.unpack("<q", self.take(8))[0]

    def fstring(self):
        n = self.i32()
        if n == 0:
            return ""
        if n > 0:
            return self.take(n)[:-1].decode("latin-1")
        return self.take(-n * 2)[:-2].decode("utf-16-le")


def read_footer(f):
    f.seek(0, 2)
    size = f.tell()
    tail_len = min(size, 512)
    f.seek(size - tail_len)
    tail = f.read(tail_len)
    idx = tail.rfind(struct.pack("<I", MAGIC))
    if idx < 17:
        raise ValueError("pak magic not found")
    r = Reader(tail, idx - 17)
    guid = r.take(16)
    enc_index = r.u8()
    r.u32()  # magic
    version = r.u32()
    index_offset = r.i64()
    index_size = r.i64()
    index_hash = r.take(20)
    if version == 9:
        r.u8()  # frozen index
    methods = []
    while r.p + 32 <= len(tail):
        name = r.take(32).split(b"\0", 1)[0].decode("ascii", "replace")
        methods.append(name)
    return {
        "file_size": size,
        "encryption_key_guid": guid.hex(),
        "encrypted_index": bool(enc_index),
        "version": version,
        "index_offset": index_offset,
        "index_size": index_size,
        "compression_methods": [m for m in methods],
    }


def decode_entry(r):
    """Decode an encoded FPakEntry (pak v10+). Returns dict."""
    value = r.u32()
    if (value & 0x3F) == 0x3F:
        block_size = r.u32()
    else:
        block_size = (value & 0x3F) << 11
    method = (value >> 23) & 0x3F
    offset = r.u32() if value & (1 << 31) else r.i64()
    usize = r.u32() if value & (1 << 30) else r.i64()
    if method != 0:
        size = r.u32() if value & (1 << 29) else r.i64()
    else:
        size = usize
    encrypted = bool(value & (1 << 22))
    nblocks = (value >> 6) & 0xFFFF
    # serialized header size that precedes data in the pak
    hdr = 8 + 8 + 8 + 4 + 20 + 1 + 4
    if method != 0:
        hdr += 4 + nblocks * 16
    blocks = []
    if nblocks == 1 and not encrypted:
        blocks.append((hdr, hdr + size))
    elif nblocks > 0:
        align = 16 if encrypted else 1
        cur = hdr
        for _ in range(nblocks):
            bs = r.u32()
            blocks.append((cur, cur + bs))
            cur += (bs + align - 1) // align * align
    return {
        "offset": offset, "size": size, "usize": usize, "method": method,
        "encrypted": encrypted, "block_size": block_size, "blocks": blocks, "hdr": hdr,
    }


def read_index(f, footer):
    enc = footer["encrypted_index"]
    if footer["version"] < 10:
        raise RuntimeError("pak version %d index not implemented" % footer["version"])
    r = Reader(read_maybe_enc(f, footer["index_offset"], footer["index_size"], enc))
    mount = r.fstring()
    num_entries = r.i32()
    r.u64()  # path hash seed
    if r.u32():
        r.i64(); r.i64(); r.take(20)
    if not r.u32():
        raise RuntimeError("no full directory index present")
    fdi_off = r.i64()
    fdi_size = r.i64()
    r.take(20)
    enc_size = r.i32()
    encoded = r.take(enc_size)
    n_files = r.i32()
    if n_files:
        raise RuntimeError("non-encoded entries not supported")
    dr = Reader(read_maybe_enc(f, fdi_off, fdi_size, enc))
    files = []
    for _ in range(dr.i32()):
        d = dr.fstring()
        for _ in range(dr.i32()):
            name = dr.fstring()
            loc = dr.i32()
            entry = decode_entry(Reader(encoded, loc)) if loc >= 0 else None
            files.append((mount + d + name, entry))
    return mount, num_entries, files


def extract_entry(f, e, methods):
    enc = e["encrypted"]
    if e["method"] == 0:
        return read_maybe_enc(f, e["offset"] + e["hdr"], e["size"], enc)
    m = methods[e["method"] - 1].lower()
    out = bytearray()
    for start, end in e["blocks"]:
        raw = read_maybe_enc(f, e["offset"] + start, end - start, enc)
        if m == "zlib":
            out += zlib.decompress(raw)
        elif m == "oodle":
            want = min(e["block_size"], e["usize"] - len(out))
            out += oodle_decompress(raw, want)
        else:
            raise RuntimeError("compression %s not supported" % m)
    return bytes(out)


_OODLE = None
BACKEND_FACTORY = None   # set by the manager (sgmm/oodle.py): () -> callable(raw, usize); None = the DLL below


def oodle_decompress(raw, usize):
    global _OODLE
    import ctypes
    if _OODLE is None and BACKEND_FACTORY is not None:
        _OODLE = BACKEND_FACTORY()
    if callable(_OODLE) and not hasattr(_OODLE, "OodleLZ_Decompress"):
        return _OODLE(raw, usize)
    if _OODLE is None:
        path = os.environ.get("OODLE_DLL") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "tools", "bin", "oo2core_9_win64.dll")
        _OODLE = ctypes.WinDLL(path)
        _OODLE.OodleLZ_Decompress.restype = ctypes.c_int64
    out = ctypes.create_string_buffer(usize)
    n = _OODLE.OodleLZ_Decompress(raw, ctypes.c_int64(len(raw)), out, ctypes.c_int64(usize),
                                  1, 0, 0, None, 0, None, None, None, 0, 3)
    if n != usize:
        raise RuntimeError("oodle decompress failed (%d != %d)" % (n, usize))
    return out.raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["footer", "list", "extract"])
    ap.add_argument("pak")
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--filter", default=None)
    ap.add_argument("--key", default=None, help="hex AES key (default: config/aes_key.txt)")
    a = ap.parse_args()
    global KEY
    kp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "aes_key.txt")
    khex = a.key or (open(kp).read().strip() if os.path.exists(kp) else None)
    if khex:
        KEY = bytes.fromhex(khex[2:] if khex.lower().startswith("0x") else khex)
    with open(a.pak, "rb") as f:
        ft = read_footer(f)
        if a.cmd == "footer":
            for k, v in ft.items():
                print("%s: %s" % (k, v))
            return
        mount, n, files = read_index(f, ft)
        rx = re.compile(a.filter, re.I) if a.filter else None
        sel = [(p, e) for p, e in files if not rx or rx.search(p)]
        if a.cmd == "list":
            print("# mount=%s entries=%d shown=%d" % (mount, n, len(sel)))
            for p, e in sel:
                if e:
                    print("%12d %s m=%d enc=%d %s" % (e["usize"], "C" if e["method"] else "-",
                                                     e["method"], e["encrypted"], p))
            return
        if not a.outdir:
            sys.exit("extract needs outdir")
        for p, e in sel:
            rel = p.replace("../../../", "")
            dst = os.path.join(a.outdir, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as o:
                o.write(extract_entry(f, e, ft["compression_methods"]))
        print("extracted %d files to %s" % (len(sel), a.outdir))


if __name__ == "__main__":
    main()
