"""The game's save (SaveGames/<steamid>.sav, a GVAS file of class PortalWarsSaveGame): read and change the equipped
character skin, so that removing a skin mod never leaves the player on an id their game no longer has.

Why: the save stores the equipped skin BY NAME (`EquippedCustomizations`, sg2-skins/docs/CONTENT_ADDITION.md). If the
mod that added it is gone, the game shows the default model but the locker shows nothing equipped, and other players are
sent the dead id (an orange placeholder on their screens) until the player picks another skin (Probe C, 2026-12-07).

`repair()` runs on every apply (the game is closed then): while the equipped skin is a base-game one it is remembered;
when it is a skin whose mod is no longer enabled, the remembered one is put back (or the mod's declared fallback).
A copy of the save is kept before each change. Only one string inside the save changes, plus the four size fields that
enclose it; the result is read back completely before it replaces the file.

Format (UE 4.27 tagged properties, verified on Evan's save 2026-12-08): top level -> StructProperty EquippedCustomizations
-> ArrayProperty EquippedCustomizations of StructProperty (21 entries) -> each entry: SlotNum (Int), CustomizationType
(Enum, "ECustomizationType::Armor" = the character skin), CustomizationValue (Str)."""
import glob
import json
import os
import shutil
import struct
import time

ARMOR = "ECustomizationType::Armor"
KEEP_BACKUPS = 5


class SaveError(ValueError):
    pass


class _R:
    def __init__(self, b, i=0):
        self.b, self.i = b, i

    def take(self, n):
        if n < 0 or self.i + n > len(self.b):
            raise SaveError("truncated at %d" % self.i)
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def fstring(self):
        n = self.i32()
        if n == 0:
            return ""
        if n > 0:
            if n > 1 << 16:
                raise SaveError("string too long at %d" % self.i)
            return self.take(n)[:-1].decode("latin-1")
        if -n > 1 << 16:
            raise SaveError("string too long at %d" % self.i)
        return self.take(-2 * n)[:-2].decode("utf-16-le")


def _w_fstring(s):
    try:
        raw = s.encode("ascii") + b"\0"
        return struct.pack("<i", len(raw)) + raw
    except UnicodeEncodeError:
        raw = s.encode("utf-16-le") + b"\0\0"
        return struct.pack("<i", -(len(raw) // 2)) + raw


def _tag(r):
    """One property tag. Returns None at "None", else a dict with name, type, size, the offset of its size field, extra
    header fields, and where its value starts."""
    name = r.fstring()
    if name == "None":
        return None
    t = {"name": name, "type": r.fstring(), "size_at": r.i}
    t["size"] = r.i32()
    r.i32()                                                  # array index
    if t["type"] == "StructProperty":
        t["struct"] = r.fstring()
        r.take(16)
    elif t["type"] == "BoolProperty":
        r.take(1)
    elif t["type"] in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
        t["inner"] = r.fstring()
    elif t["type"] == "MapProperty":
        t["inner"] = (r.fstring(), r.fstring())
    if r.take(1) != b"\0":
        r.take(16)                                           # property guid
    t["value_at"] = r.i
    if t["size"] < 0 or r.i + t["size"] > len(r.b):
        raise SaveError("bad size for %s" % name)
    return t


def _header_end(b):
    r = _R(b)
    if r.take(4) != b"GVAS":
        raise SaveError("not a GVAS save")
    r.i32(); r.i32()                                         # save game version, package version
    r.take(10)                                               # engine major/minor/patch (u16) + changelist (u32)
    r.fstring()                                              # branch
    r.i32()                                                  # custom version format
    n = r.i32()
    if not 0 <= n < 10000:
        raise SaveError("bad custom version count")
    r.take(20 * n)
    r.fstring()                                              # save game class
    return r.i


def _walk_top(b):
    """[tag] of every top-level property; checks the list ends with None."""
    r, out = _R(b, _header_end(b)), []
    while True:
        t = _tag(r)
        if t is None:
            return out, r.i
        out.append(t)
        r.i = t["value_at"] + t["size"]


def equipped(b):
    """[(type, value, info)] of the save's EquippedCustomizations, info = offsets needed to change the value."""
    tops, _end = _walk_top(b)
    st = [t for t in tops if t["name"] == "EquippedCustomizations" and t["type"] == "StructProperty"]
    if len(st) != 1:
        raise SaveError("no EquippedCustomizations in the save")
    st = st[0]
    r = _R(b, st["value_at"])
    arr = None
    while True:
        t = _tag(r)
        if t is None:
            break
        if t["name"] == "EquippedCustomizations" and t["type"] == "ArrayProperty" and t.get("inner") == "StructProperty":
            arr = t
        r.i = t["value_at"] + t["size"]
    if arr is None or r.i != st["value_at"] + st["size"]:
        raise SaveError("unexpected EquippedCustomizations layout")
    r = _R(b, arr["value_at"])
    count = r.i32()
    inner = _tag(r)
    if inner is None or inner["type"] != "StructProperty" or not 0 <= count <= 1000:
        raise SaveError("unexpected EquippedCustomizations array")
    out = []
    for _ in range(count):
        kind = value = None
        while True:
            t = _tag(r)
            if t is None:
                break
            if t["name"] == "CustomizationType" and t["type"] in ("EnumProperty", "ByteProperty"):
                kind = _R(b, t["value_at"]).fstring()
            elif t["name"] == "CustomizationValue" and t["type"] == "StrProperty":
                value = (_R(b, t["value_at"]).fstring(), t)
            r.i = t["value_at"] + t["size"]
        if kind is not None and value is not None:
            out.append((kind, value[0], {"str": value[1], "sizes": (st["size_at"], arr["size_at"], inner["size_at"])}))
    if r.i != arr["value_at"] + arr["size"] or r.i != inner["value_at"] + inner["size"]:
        raise SaveError("EquippedCustomizations sizes don't add up")
    return out


def armor(b):
    """The equipped character skin's id (or None)."""
    vals = [v for k, v, _ in equipped(b) if k == ARMOR]
    return vals[0] if len(vals) == 1 else None


def set_armor(b, new):
    """The save with the equipped character skin changed to `new`; read back before it is returned."""
    entries = [(k, v, info) for k, v, info in equipped(b) if k == ARMOR]
    if len(entries) != 1:
        raise SaveError("expected one equipped character, found %d" % len(entries))
    _k, old, info = entries[0]
    s = info["str"]
    blob = _w_fstring(new)
    delta = len(blob) - s["size"]
    out = bytearray(b[:s["value_at"]] + blob + b[s["value_at"] + s["size"]:])
    for at in (s["size_at"],) + info["sizes"]:              # the string's own tag, then the three around it
        cur = struct.unpack_from("<i", out, at)[0]
        struct.pack_into("<i", out, at, cur + delta if at != s["size_at"] else len(blob))
    out = bytes(out)
    before = [(k, v) for k, v, _ in equipped(b)]
    after = [(k, v) for k, v, _ in equipped(out)]
    want = [(k, new if k == ARMOR else v) for k, v in before]
    tops_b, end_b = _walk_top(b)
    tops_o, end_o = _walk_top(out)
    if after != want or [t["name"] for t in tops_b] != [t["name"] for t in tops_o] or b[end_b:] != out[end_o:]:
        raise SaveError("internal error: the changed save does not read back")
    return out


# ------------------------------------------------------------------ repair on apply
def _memory_file():
    from . import paths
    return os.path.join(paths.home(), "saves.json")


def _load_memory():
    try:
        with open(_memory_file(), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        m = {}
    m.setdefault("known", {})
    m.setdefault("last_vanilla", {})
    return m


def _cosmetics(s, mids):
    from . import state
    out = {}
    for mid in mids:
        try:
            man = state.manifest(s, mid)
        except Exception:                                    # a broken install is reported elsewhere
            continue
        for c in man.get("cosmetics") or []:
            if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("fallback"), str):
                out[c["id"]] = c["fallback"]
    return out


def save_files(game):
    """The game's save files. With an isolated manager data folder (SGMM_HOME: tests, trial runs) only SGMM_SAVE_DIR is
    looked at, so a test never reads or changes the player's real save."""
    from . import osdep
    if os.environ.get("SGMM_SAVE_DIR") or os.environ.get("SGMM_HOME"):
        d = os.environ.get("SGMM_SAVE_DIR")
        return sorted(glob.glob(os.path.join(d, "*.sav"))) if d else []
    saved = osdep.game_saved_dir(game)
    if not saved:
        return []
    return sorted(glob.glob(os.path.join(saved, "SaveGames", "*.sav")))


def repair(game, s, log=print, files=None):
    """Remember the base-game character skin; put it back when the equipped skin's mod is no longer enabled.
    Never raises: a save it can't read is left alone (logged)."""
    mem = _load_memory()
    known = dict(mem["known"])
    known.update(_cosmetics(s, list(s.get("installed", {}))))
    enabled = set(_cosmetics(s, list(s.get("enabled", []))))
    changed = []
    for path in (save_files(game) if files is None else files):
        name = os.path.basename(path)
        try:
            with open(path, "rb") as f:
                data = f.read()
            cur = armor(data)
            if cur is None:
                continue
            if cur not in known:
                mem["last_vanilla"][name] = cur
                continue
            if cur in enabled:
                continue
            new = mem["last_vanilla"].get(name) or known[cur]
            out = set_armor(data, new)
            bdir = os.path.join(os.path.dirname(_memory_file()), "save-backups")
            os.makedirs(bdir, exist_ok=True)
            shutil.copy2(path, os.path.join(bdir, "%s.%s" % (name, time.strftime("%Y%m%d-%H%M%S"))))
            for old in sorted(glob.glob(os.path.join(bdir, name + ".*")))[:-KEEP_BACKUPS]:
                os.remove(old)
            tmp = path + ".sgmm-tmp"
            with open(tmp, "wb") as f:
                f.write(out)
            os.replace(tmp, path)
            changed.append((name, cur, new))
            log("your equipped character %s came from a mod that is now off: switched back to %s" % (cur, new))
        except (OSError, SaveError) as e:
            log("note: could not check the equipped character in %s (%s)" % (name, e))
    mem["known"] = known
    try:
        with open(_memory_file(), "w", encoding="utf-8") as f:
            json.dump(mem, f, indent=1)
    except OSError:
        pass
    return changed
