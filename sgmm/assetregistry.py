"""Reader and writer for Unreal Engine 4.27's cooked asset registry (`PortalWars/AssetRegistry.bin`, FAssetRegistryVersion 8 = "FixedTags").

Why: the game finds characters, skins and every other cosmetic by asking the asset registry for primary assets (docs: sg2-skins/docs/CONTENT_ADDITION.md).
A new asset that is not listed in this file is invisible to the game, so a mod that ADDS content must add entries here. The manager keeps the player's
pristine copy (extracted from their own game, like the sound banks) and writes ONE patched file.

The layout (checked against the game's own file, byte for byte; format reference: CUE4Parse `AssetRegistry/*`, Unreal Engine `AssetRegistryState.cpp`):
    header      FGuid (16) + int32 version                       (version >= 17 would add a bool; ours is 8)
    names       FNameBatch: int32 count, int32 string bytes, uint64 hash version, uint64 hash[count], uint16 header[count] (big endian,
                bit 15 = wide, low 15 bits = length), then the strings, back to back, no terminators
    tag store   uint32 magic, int32 x11 counts, then the arrays (see Store)
    assets      int32 count, then per asset: ObjectPath, PackagePath, AssetClass, PackageName, AssetName (FNames), tag map (uint64 handle), bundle data,
                chunk ids, package flags
    dependency  int64 section size, int32 node count, then the nodes (kept as raw bytes: we never edit them)
    packages    int32 count, per package: FName, int64 disk size, FGuid, FMD5Hash (uint32 valid + 16 bytes)
FNames inside the registry are uint32 name index (bit 31 set: a uint32 "number" follows).
Names carry a 64-bit hash (CityHash64 of the lower-cased text, ANSI or UTF-16); a wrong hash makes the engine's name lookups miss, so `city_hash64`
is verified against all 264,000 names of the real file by the tests.

Python 3.8 compatible (the manager is built with it). Nothing here touches the game folder.
"""
import struct

NUMBERED = 0x80000000
HASH_VERSION = 0xC1640000
VERSION_GUID = bytes.fromhex("e79e7f713a49b0e93291b3880781381b")
END_MAGIC = 0x87654321
OLD_BEGIN_MAGIC = 0x12345678
BEGIN_MAGIC = 0x12345679
M64 = (1 << 64) - 1

# value types of the tag store (low 3 bits of a value id)
V_ANSI, V_WIDE, V_NUMBERLESS_NAME, V_NAME, V_NUMBERLESS_EXPORT, V_EXPORT, V_TEXT = range(7)


class RegistryError(ValueError):
    pass


# ------------------------------------------------------------------ CityHash64 (v1.1, as in Unreal's Core)
_K0 = 0xc3a5c85c97cb3127
_K1 = 0xb492b66fbe98f273
_K2 = 0x9ae16a3b2f90404f
_KMUL = 0x9ddfea08eb382d69


def _rot(v, s):
    return v if s == 0 else ((v >> s) | (v << (64 - s))) & M64


def _f64(b, i):
    return int.from_bytes(b[i:i + 8], "little")


def _f32(b, i):
    return int.from_bytes(b[i:i + 4], "little")


def _shift_mix(v):
    return v ^ (v >> 47)


def _bswap(v):
    return int.from_bytes(v.to_bytes(8, "little"), "big")


def _hash_len16(u, v, mul=_KMUL):
    a = ((u ^ v) * mul) & M64
    a ^= a >> 47
    b = ((v ^ a) * mul) & M64
    b ^= b >> 47
    return (b * mul) & M64


def _len0to16(s, n):
    if n >= 8:
        mul = (_K2 + n * 2) & M64
        a = (_f64(s, 0) + _K2) & M64
        b = _f64(s, n - 8)
        c = (_rot(b, 37) * mul + a) & M64
        d = ((_rot(a, 25) + b) * mul) & M64
        return _hash_len16(c, d, mul)
    if n >= 4:
        mul = (_K2 + n * 2) & M64
        a = _f32(s, 0)
        return _hash_len16((n + (a << 3)) & M64, _f32(s, n - 4), mul)
    if n > 0:
        a, b, c = s[0], s[n >> 1], s[n - 1]
        y = (a + (b << 8)) & 0xFFFFFFFF
        z = (n + (c << 2)) & 0xFFFFFFFF
        return (_shift_mix((y * _K2) & M64 ^ (z * _K0) & M64) * _K2) & M64
    return _K2


def _len17to32(s, n):
    mul = (_K2 + n * 2) & M64
    a = (_f64(s, 0) * _K1) & M64
    b = _f64(s, 8)
    c = (_f64(s, n - 8) * mul) & M64
    d = (_f64(s, n - 16) * _K2) & M64
    return _hash_len16((_rot((a + b) & M64, 43) + _rot(c, 30) + d) & M64, (a + _rot((b + _K2) & M64, 18) + c) & M64, mul)


def _weak32(w, x, y, z, a, b):
    a = (a + w) & M64
    b = _rot((b + a + z) & M64, 21)
    c = a
    a = (a + x) & M64
    a = (a + y) & M64
    b = (b + _rot(a, 44)) & M64
    return (a + z) & M64, (b + c) & M64


def _weak32s(s, i, a, b):
    return _weak32(_f64(s, i), _f64(s, i + 8), _f64(s, i + 16), _f64(s, i + 24), a, b)


def _len33to64(s, n):
    mul = (_K2 + n * 2) & M64
    a = (_f64(s, 0) * _K2) & M64
    b = _f64(s, 8)
    c = _f64(s, n - 24)
    d = _f64(s, n - 32)
    e = (_f64(s, 16) * _K2) & M64
    f = (_f64(s, 24) * 9) & M64
    g = _f64(s, n - 8)
    h = (_f64(s, n - 16) * mul) & M64
    u = (_rot((a + g) & M64, 43) + (_rot(b, 30) + c) * 9) & M64
    v = ((((a + g) & M64) ^ d) + f + 1) & M64
    w = (_bswap(((u + v) * mul) & M64) + h) & M64
    x = (_rot((e + f) & M64, 42) + c) & M64
    y = ((_bswap(((v + w) * mul) & M64) + g) * mul) & M64
    z = (e + f + c) & M64
    a = (_bswap((((x + z) * mul) + y) & M64) + b) & M64
    b = (_shift_mix((((z + a) * mul) + d + h) & M64) * mul) & M64
    return (b + x) & M64


def city_hash64(s):
    n = len(s)
    if n <= 32:
        return _len0to16(s, n) if n <= 16 else _len17to32(s, n)
    if n <= 64:
        return _len33to64(s, n)
    x = _f64(s, n - 40)
    y = (_f64(s, n - 16) + _f64(s, n - 56)) & M64
    z = _hash_len16((_f64(s, n - 48) + n) & M64, _f64(s, n - 24))
    v = _weak32s(s, n - 64, n, z)
    w = _weak32s(s, n - 32, (y + _K1) & M64, x)
    x = (x * _K1 + _f64(s, 0)) & M64
    n = (n - 1) & ~63
    i = 0
    while True:
        x = (_rot((x + y + v[0] + _f64(s, i + 8)) & M64, 37) * _K1) & M64
        y = (_rot((y + v[1] + _f64(s, i + 48)) & M64, 42) * _K1) & M64
        x ^= w[1]
        y = (y + v[0] + _f64(s, i + 40)) & M64
        z = (_rot((z + w[0]) & M64, 33) * _K1) & M64
        v = _weak32s(s, i, (v[1] * _K1) & M64, (x + w[0]) & M64)
        w = _weak32s(s, i + 32, (z + w[1]) & M64, (y + _f64(s, i + 16)) & M64)
        z, x = x, z
        i += 64
        n -= 64
        if n == 0:
            break
    return _hash_len16((_hash_len16(v[0], w[0]) + _shift_mix(y) * _K1 + z) & M64, (_hash_len16(v[1], w[1]) + x) & M64)


def name_hash(text):
    """The hash the engine stores for a name: CityHash64 of the lower-cased characters (ANSI bytes, or UTF-16 when the name is not plain ASCII)."""
    low = text.lower()
    try:
        raw = low.encode("ascii")
    except UnicodeEncodeError:
        raw = low.encode("utf-16-le")
    return city_hash64(raw)


# ------------------------------------------------------------------ reading helpers
class _Reader:
    def __init__(self, data):
        self.d = data
        self.p = 0

    def u32(self):
        v = struct.unpack_from("<I", self.d, self.p)[0]
        self.p += 4
        return v

    def i32(self):
        v = struct.unpack_from("<i", self.d, self.p)[0]
        self.p += 4
        return v

    def i64(self):
        v = struct.unpack_from("<q", self.d, self.p)[0]
        self.p += 8
        return v

    def u64(self):
        v = struct.unpack_from("<Q", self.d, self.p)[0]
        self.p += 8
        return v

    def raw(self, n):
        if n < 0 or self.p + n > len(self.d):
            raise RegistryError("registry ends early (needs %d bytes at %d of %d)" % (n, self.p, len(self.d)))
        v = self.d[self.p:self.p + n]
        self.p += n
        return v

    def fname(self):
        i = self.u32()
        if i & NUMBERED:
            return (i & ~NUMBERED, self.u32())
        return (i, None)

    def fstring(self):
        n = self.i32()
        if n == 0:
            return ""
        if n > 0:
            return self.raw(n)[:-1].decode("latin-1")
        return self.raw(-n * 2)[:-2].decode("utf-16-le")


def _w_fname(out, f):
    if f[1] is None:
        out.append(struct.pack("<I", f[0]))
    else:
        out.append(struct.pack("<II", f[0] | NUMBERED, f[1]))


def _w_fstring(out, s):
    if s == "":
        out.append(struct.pack("<i", 0))
    else:
        try:
            out.append(struct.pack("<i", len(s) + 1) + s.encode("ascii") + b"\0")
        except UnicodeEncodeError:
            out.append(struct.pack("<i", -(len(s) + 1)) + s.encode("utf-16-le") + b"\0\0")


class Asset:
    """One FAssetData. `names` are FName tuples (index, number|None). `tags` = (numberless, [(key, valueId)]) read back out of the store on demand."""
    __slots__ = ("object_path", "package_path", "asset_class", "package_name", "asset_name", "map_handle", "bundles", "chunk_ids", "package_flags")


class Registry:
    def __init__(self):
        self.header = b""
        self.names = []                 # str, in file order
        self.hashes = []
        self.wide_names = []            # bool per name
        self.name_index = {}
        # tag store
        self.store_magic = BEGIN_MAGIC
        self.numberless_names = []
        self.names_list = []            # FName tuples
        self.numberless_export = []     # (class, object, package)
        self.export_paths = []          # (classFName, objectFName, packageFName)
        self.texts = []
        self.ansi_offsets = []
        self.wide_offsets = []
        self.ansi = b""
        self.wide_strings = b""
        self.numberless_pairs = []      # (key name index, value id)
        self.pairs = []                 # (FName key, value id)
        self.assets = []
        self.dep_section = b""          # raw, including its int64 size prefix
        self.packages = []              # (FName, disk size, guid bytes, md5 valid, md5 bytes)
        self.trailer = b""

    # -------------------------------------------------------------- parse
    @classmethod
    def parse(cls, data):
        r = _Reader(data)
        reg = cls()
        reg.header = r.raw(20)
        if reg.header[:16] != VERSION_GUID:
            raise RegistryError("not an Unreal asset registry (header GUID differs)")
        version = struct.unpack("<i", reg.header[16:])[0]
        if version != 8:
            raise RegistryError("asset registry version %d: only version 8 (Unreal 4.27 'FixedTags') is supported" % version)
        # names
        count = r.i32()
        strbytes = r.i32()
        if r.u64() != HASH_VERSION:
            raise RegistryError("unknown name hash version")
        reg.hashes = list(struct.unpack_from("<%dQ" % count, r.raw(8 * count)))
        heads = struct.unpack_from(">%dH" % count, r.raw(2 * count))
        blob = r.raw(strbytes)
        pos = 0
        reg.names, reg.wide_names = [], []
        for h in heads:
            wide = bool(h & 0x8000)
            ln = h & 0x7FFF
            if wide:
                reg.names.append(blob[pos:pos + 2 * ln].decode("utf-16-le"))
                pos += 2 * ln
            else:
                reg.names.append(blob[pos:pos + ln].decode("latin-1"))
                pos += ln
            reg.wide_names.append(wide)
        if pos != strbytes:
            raise RegistryError("name strings do not add up (%d vs %d)" % (pos, strbytes))
        reg.name_index = {}
        for i, n in enumerate(reg.names):
            reg.name_index.setdefault(n, i)
        # tag store
        reg.store_magic = r.u32()
        if reg.store_magic not in (OLD_BEGIN_MAGIC, BEGIN_MAGIC):
            raise RegistryError("tag store magic %08x unknown" % reg.store_magic)
        text_first = reg.store_magic == BEGIN_MAGIC
        n = [r.i32() for _ in range(11)]
        if text_first:                                      # the 4.27 order: the text values come first, after the size of their block (recomputed on write)
            r.raw(4)
            reg.texts = [r.fstring() for _ in range(n[4])]
        reg.numberless_names = list(struct.unpack_from("<%dI" % n[0], r.raw(4 * n[0])))
        reg.names_list = [r.fname() for _ in range(n[1])]
        reg.numberless_export = [(r.u32(), r.u32(), r.u32()) for _ in range(n[2])]
        reg.export_paths = [(r.fname(), r.fname(), r.fname()) for _ in range(n[3])]
        if not text_first:
            reg.texts = [r.fstring() for _ in range(n[4])]
        reg.ansi_offsets = list(struct.unpack_from("<%dI" % n[5], r.raw(4 * n[5])))
        reg.wide_offsets = list(struct.unpack_from("<%dI" % n[6], r.raw(4 * n[6])))
        reg.ansi = r.raw(n[7])
        reg.wide_strings = r.raw(n[8] * 2)
        reg.numberless_pairs = [(r.u32(), r.u32()) for _ in range(n[9])]
        reg.pairs = [(r.fname(), r.u32()) for _ in range(n[10])]
        if r.u32() != END_MAGIC:
            raise RegistryError("tag store end marker missing")
        # assets
        for _ in range(r.i32()):
            a = Asset()
            a.object_path = r.fname()
            a.package_path = r.fname()
            a.asset_class = r.fname()
            a.package_name = r.fname()
            a.asset_name = r.fname()
            a.map_handle = r.u64()
            bundles = []
            for _b in range(r.i32()):
                bname = r.fname()
                items = [(r.fname(), r.fstring()) for _i in range(r.i32())]
                bundles.append((bname, items))
            a.bundles = bundles
            a.chunk_ids = [r.i32() for _c in range(r.i32())]
            a.package_flags = r.u32()
            reg.assets.append(a)
        # dependency section (raw)
        start = r.p
        size = r.i64()
        r.raw(size)
        reg.dep_section = data[start:r.p]
        # package data
        for _ in range(r.i32()):
            name = r.fname()
            disk = r.i64()
            guid = r.raw(16)
            valid = r.u32()
            md5 = r.raw(16) if valid else b""
            reg.packages.append((name, disk, guid, valid, md5))
        reg.trailer = data[r.p:]
        if reg.trailer:
            raise RegistryError("%d unread bytes after the package data" % len(reg.trailer))
        return reg

    # -------------------------------------------------------------- write
    def serialize(self):
        out = [self.header]
        n = len(self.names)
        strings = bytearray()
        heads = []
        for s, w in zip(self.names, self.wide_names):
            if w:
                strings += s.encode("utf-16-le")
            else:
                strings += s.encode("latin-1")
            heads.append(len(s) | (0x8000 if w else 0))
        out.append(struct.pack("<iiQ", n, len(strings), HASH_VERSION))
        out.append(struct.pack("<%dQ" % n, *self.hashes))
        out.append(struct.pack(">%dH" % n, *heads))
        out.append(bytes(strings))
        out.append(struct.pack("<I", self.store_magic))
        out.append(struct.pack("<11i", len(self.numberless_names), len(self.names_list), len(self.numberless_export), len(self.export_paths),
                               len(self.texts), len(self.ansi_offsets), len(self.wide_offsets), len(self.ansi), len(self.wide_strings) // 2,
                               len(self.numberless_pairs), len(self.pairs)))
        text_first = self.store_magic == BEGIN_MAGIC
        if text_first:
            tb = []
            for t in self.texts:
                _w_fstring(tb, t)
            tb = b"".join(tb)
            out.append(struct.pack("<I", len(tb)))          # the 4 bytes before the texts are the size of the text block
            out.append(tb)
        out.append(struct.pack("<%dI" % len(self.numberless_names), *self.numberless_names))
        for f in self.names_list:
            _w_fname(out, f)
        for t in self.numberless_export:
            out.append(struct.pack("<III", *t))
        for t in self.export_paths:
            for f in t:
                _w_fname(out, f)
        if not text_first:
            for s in self.texts:
                _w_fstring(out, s)
        out.append(struct.pack("<%dI" % len(self.ansi_offsets), *self.ansi_offsets))
        out.append(struct.pack("<%dI" % len(self.wide_offsets), *self.wide_offsets))
        out.append(self.ansi)
        out.append(self.wide_strings)
        for k, v in self.numberless_pairs:
            out.append(struct.pack("<II", k, v))
        for k, v in self.pairs:
            _w_fname(out, k)
            out.append(struct.pack("<I", v))
        out.append(struct.pack("<I", END_MAGIC))
        out.append(struct.pack("<i", len(self.assets)))
        for a in self.assets:
            for f in (a.object_path, a.package_path, a.asset_class, a.package_name, a.asset_name):
                _w_fname(out, f)
            out.append(struct.pack("<Q", a.map_handle))
            out.append(struct.pack("<i", len(a.bundles)))
            for bname, items in a.bundles:
                _w_fname(out, bname)
                out.append(struct.pack("<i", len(items)))
                for f, s in items:
                    _w_fname(out, f)
                    _w_fstring(out, s)
            out.append(struct.pack("<i", len(a.chunk_ids)))
            out.append(struct.pack("<%di" % len(a.chunk_ids), *a.chunk_ids))
            out.append(struct.pack("<I", a.package_flags))
        out.append(self.dep_section)
        out.append(struct.pack("<i", len(self.packages)))
        for name, disk, guid, valid, md5 in self.packages:
            _w_fname(out, name)
            out.append(struct.pack("<q", disk))
            out.append(guid)
            out.append(struct.pack("<I", valid))
            out.append(md5)
        out.append(self.trailer)
        return b"".join(out)

    # -------------------------------------------------------------- names
    def text_of(self, f):
        base = self.names[f[0]]
        return base if f[1] is None or f[1] == 0 else "%s_%d" % (base, f[1] - 1)

    def add_name(self, text):
        """Index of a name, appended (with its engine hash) when new. No `_N` splitting: the registry stores whole strings as plain names."""
        i = self.name_index.get(text)
        if i is not None:
            return i
        self.names.append(text)
        self.hashes.append(name_hash(text))
        self.wide_names.append(not text.isascii())
        self.name_index[text] = len(self.names) - 1
        return len(self.names) - 1

    def fname(self, text):
        return (self.add_name(text), None)

    # -------------------------------------------------------------- tags
    def tags_of(self, a):
        """The asset's tag map as an ordered list of (key text, value text)."""
        numberless = bool(a.map_handle >> 63)
        num = (a.map_handle >> 32) & 0xFFFF
        begin = a.map_handle & 0xFFFFFFFF
        out = []
        for j in range(begin, begin + num):
            if numberless:
                k, v = self.numberless_pairs[j]
                key = self.names[k]
            else:
                kf, v = self.pairs[j]
                key = self.text_of(kf)
            out.append((key, self.value_text(v)))
        return out

    def value_text(self, vid):
        t = vid & 7
        i = vid >> 3
        if t == V_ANSI:
            o = self.ansi_offsets[i]
            return self.ansi[o:self.ansi.index(b"\0", o)].decode("utf-8", "replace")
        if t == V_WIDE:
            o = self.wide_offsets[i]
            e = o
            while self.wide_strings[e:e + 2] != b"\0\0":
                e += 2
            return self.wide_strings[o:e].decode("utf-16-le")
        if t == V_NUMBERLESS_NAME:
            return self.names[self.numberless_names[i]]
        if t == V_NAME:
            return self.text_of(self.names_list[i])
        if t == V_NUMBERLESS_EXPORT:
            c, o, p = self.numberless_export[i]
            return "%s'%s.%s'" % (self.names[c], self.names[p], self.names[o])
        if t == V_EXPORT:
            c, o, p = self.export_paths[i]
            return "%s'%s.%s'" % (self.text_of(c), self.text_of(p), self.text_of(o))
        return self.texts[i]

    def add_ansi(self, text):
        raw = text.encode("utf-8")
        self.ansi_offsets.append(len(self.ansi))
        self.ansi += raw + b"\0"
        return ((len(self.ansi_offsets) - 1) << 3) | V_ANSI

    # -------------------------------------------------------------- find / add assets
    def find(self, package_name):
        i = self.name_index.get(package_name)
        if i is None:
            return None
        for a in self.assets:
            if a.package_name[0] == i:
                return a
        return None

    def clone_asset(self, template_package, package_name, asset_name, tags=None):
        """Add an asset that looks like `template_package`'s asset (same class, chunk ids, flags and tags) at a new package path.
        `tags` replaces tag values by key: {"PrimaryAssetName": "Character_Uma_Mihono"}. Values stay the template's kind (ANSI text, name, ...).
        Returns the new Asset. The package path is the package name minus its last segment."""
        t = self.find(template_package)
        if t is None:
            raise RegistryError("template asset not in the registry: " + template_package)
        tags = dict(tags or {})
        path = package_name.rsplit("/", 1)[0]
        a = Asset()
        a.package_path = self.fname(path)
        a.package_name = self.fname(package_name)
        a.asset_name = self.fname(asset_name)
        a.object_path = self.fname("%s.%s" % (package_name, asset_name))
        a.asset_class = t.asset_class
        a.bundles = [(b, list(items)) for b, items in t.bundles]
        a.chunk_ids = list(t.chunk_ids)
        a.package_flags = t.package_flags
        numberless = bool(t.map_handle >> 63)
        num = (t.map_handle >> 32) & 0xFFFF
        begin = t.map_handle & 0xFFFFFFFF
        newbegin = len(self.numberless_pairs) if numberless else len(self.pairs)
        for j in range(begin, begin + num):
            if numberless:
                k, v = self.numberless_pairs[j]
                key = self.names[k]
            else:
                kf, v = self.pairs[j]
                key = self.text_of(kf)
            if key in tags:
                v = self._replace_value(v, tags.pop(key))
            if numberless:
                self.numberless_pairs.append((k, v))
            else:
                self.pairs.append((kf, v))
        if tags:
            raise RegistryError("template has no tag(s): " + ", ".join(sorted(tags)))
        a.map_handle = (int(numberless) << 63) | (num << 32) | newbegin
        self.assets.append(a)
        # package data: the same record as the template's, renamed (disk size and hash are only used by tools that download/verify)
        for name, disk, guid, valid, md5 in list(self.packages):
            if name == t.package_name:
                self.packages.append((a.package_name, disk, guid, valid, md5))
                break
        return a

    def _replace_value(self, vid, text):
        t = vid & 7
        if t == V_ANSI:
            return self.add_ansi(text)
        if t == V_NUMBERLESS_NAME:
            self.numberless_names.append(self.add_name(text))
            return ((len(self.numberless_names) - 1) << 3) | V_NUMBERLESS_NAME
        if t == V_NAME:
            self.names_list.append(self.fname(text))
            return ((len(self.names_list) - 1) << 3) | V_NAME
        if t == V_TEXT:
            self.texts.append(text)
            return ((len(self.texts) - 1) << 3) | V_TEXT
        raise RegistryError("cannot replace a tag value of kind %d" % t)


def invtext(text):
    """A culture-invariant display text as the registry writes it into a DisplayName / Description tag."""
    return 'INVTEXT("%s")' % text.replace("\\", "\\\\").replace('"', '\\"')


def load(path):
    with open(path, "rb") as f:
        return Registry.parse(f.read())
