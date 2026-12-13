"""Read which assets an IoStore container (.utoc) holds. Read-only; never touches the game.

Container mods (the `container` op) ship finished .utoc/.ucas files. The manager only needs their directory index
(the list of asset paths) to notice two mods overriding the same asset, so this reads just that part of the .utoc
(TOC versions 3+; verified on Splitgate's own containers and on retoc output). The game's own containers are
AES-encrypted: with `key` (bytes) they are read too, without one they report None.
"""
import struct

NONE = 0xFFFFFFFF


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


class _Reader:
    def __init__(self, b):
        self.b, self.o = b, 0

    def u32(self):
        v = _u32(self.b, self.o)
        self.o += 4
        return v

    def fstr(self):
        n = struct.unpack_from("<i", self.b, self.o)[0]
        self.o += 4
        if n == 0:
            return ""
        if n < 0:
            raw = self.b[self.o:self.o - n * 2]
            self.o += -n * 2
            return raw.decode("utf-16-le").rstrip("\0")
        raw = self.b[self.o:self.o + n]
        self.o += n
        return raw.decode("latin-1").rstrip("\0")


def _dir_blob(b):
    """The directory index bytes of a .utoc, or (None, encrypted) if there isn't a usable one."""
    if len(b) < 0x58 or b[:16] != b"-==--==--==--==-":
        raise ValueError("not a .utoc file")
    version, hdr_size = b[0x10], _u32(b, 0x14)
    n_entries, n_blocks, block_entry = _u32(b, 0x18), _u32(b, 0x1C), _u32(b, 0x20)
    n_methods, method_len, dir_size = _u32(b, 0x24), _u32(b, 0x28), _u32(b, 0x30)
    flags = b[0x50]
    o = hdr_size + n_entries * 12 + n_entries * 10          # chunk ids, offsets and lengths
    if version >= 4:
        o += _u32(b, 0x54) * 4                               # perfect-hash seeds
        if version >= 5:
            o += _u32(b, 0x60) * 4                           # chunks without a perfect hash
    o += n_blocks * block_entry + n_methods * method_len
    if flags & 4:                                            # signed: hashes of every block
        o += 4 + struct.unpack_from("<i", b, o)[0] * 2 + n_blocks * 20
    return b[o:o + dir_size], bool(flags & 2)


def _walk(blob, entries=False):
    r = _Reader(blob)
    mount = r.fstr()
    dirs = [(r.u32(), r.u32(), r.u32(), r.u32()) for _ in range(r.u32())]
    files = [(r.u32(), r.u32(), r.u32()) for _ in range(r.u32())]
    strings = [r.fstr() for _ in range(r.u32())]
    out, stack = [], [(0, mount)]
    while stack:
        d, path = stack.pop()
        name, child, sibling, f = dirs[d]
        here = path if name == NONE else path + strings[name] + "/"
        while f != NONE:
            fname, nxt, user = files[f]
            out.append((here + strings[fname], user) if entries else here + strings[fname])
            f = nxt
        if child != NONE:
            stack.append((child, here))
        if sibling != NONE:
            stack.append((sibling, path))
    return out


def assets(utoc, key=None):
    """The asset paths a container holds, e.g. ['../../../PortalWars/Content/.../SK_Adam.uasset', ...]. None when the
    index is encrypted and no key was given. Raises ValueError for a file that is not a readable .utoc."""
    try:
        blob, encrypted = _dir_blob(open(utoc, "rb").read())
        if encrypted:
            if key is None:
                return None
            from .vendor import pakinfo
            pakinfo.KEY = key
            blob = pakinfo.decrypt(blob)
        return _walk(blob)
    except (struct.error, IndexError, UnicodeDecodeError) as e:
        raise ValueError("unreadable .utoc %s: %s" % (utoc, e))


META_SIZE = 33          # FIoStoreTocEntryMeta: a 32-byte chunk hash (SHA-1 in the first 20) + flags; after the directory index


def asset_hashes(utoc):
    """{asset path: hex hash of its chunk} for an unencrypted container (mod containers), read from the toc's chunk
    metadata. Two containers whose copies of an asset have the same hash ship the same bytes (e.g. the base game's
    skeletons, which every character container carries unmodified: checked 2026-12-07, retoc fills these hashes).
    None for an encrypted index. Raises ValueError for a file that is not a readable .utoc."""
    try:
        b = open(utoc, "rb").read()
        blob, encrypted = _dir_blob(b)
        if encrypted:
            return None
        n_entries, dir_size = _u32(b, 0x18), _u32(b, 0x30)
        metas = b.rfind(blob) + dir_size
        if len(b) - metas != n_entries * META_SIZE:
            raise ValueError("chunk metadata does not follow the directory index")
        out = {}
        for path, entry in _walk(blob, entries=True):
            h = b[metas + entry * META_SIZE:metas + entry * META_SIZE + 20]
            out[path] = h.hex() if len(h) == 20 and any(h) else None
        return out
    except (struct.error, IndexError, UnicodeDecodeError) as e:
        raise ValueError("unreadable .utoc %s: %s" % (utoc, e))
