"""Wwise soundbank (.bnk, bank version 134 / Wwise 2019.1) editing: merge, extend events, rotate playlists,
replace embedded media.

Extending and rotating rewrite only the HIRC chunk (the object hierarchy); BKHD / DIDX / DATA (including a
bank's embedded voice media) stay byte-identical. Only replace_media rebuilds DIDX / DATA.

Rules learned the hard way (see docs/ARCHITECTURE.md):
  * objects added to a bank must be placed BEFORE the events that reference them -- Wwise resolves an
    event's actions while loading the event; appended-after objects make the whole bank fail to load;
  * Wwise IDs are the 32-bit FNV-1 hash of the lower-cased name (fnv()).
"""
import struct

HIRC_SOUND = 2
HIRC_EVENT = 4
HIRC_ACTION = 3
ACTION_PLAY = 0x0403


# ---------------------------------------------------------------- chunk / object parsing
def fnv(name):
    """Wwise short ID: 32-bit FNV-1 of the lower-cased name."""
    h = 2166136261
    for b in name.lower().encode():
        h = ((h * 16777619) & 0xFFFFFFFF) ^ b
    return h


def chunks(d):
    """[[tag, body], ...] for a bank's top-level chunks."""
    out, p = [], 0
    while p + 8 <= len(d):
        tag, size = d[p:p + 4], struct.unpack_from("<I", d, p + 4)[0]
        out.append([tag, d[p + 8:p + 8 + size]])
        p += 8 + size
    return out


def hirc_objects(body):
    """[(type, id, raw), ...] where raw includes the 5-byte object header."""
    n = struct.unpack_from("<I", body, 0)[0]
    objs, p = [], 4
    for _ in range(n):
        t, size = body[p], struct.unpack_from("<I", body, p + 1)[0]
        raw = body[p:p + 5 + size]
        objs.append((t, struct.unpack_from("<I", raw, 5)[0], raw))
        p += 5 + size
    if p != len(body):
        raise ValueError("HIRC parse mismatch (%d != %d)" % (p, len(body)))
    return objs


def event_actions(raw):
    """Action IDs of a CAkEvent object (v134: var-int count, then u32 ids)."""
    p = 9
    n, shift = 0, 0
    while True:
        b = raw[p]
        p += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            break
        shift += 7
    return [struct.unpack_from("<I", raw, p + 4 * i)[0] for i in range(n)]


def action_type(raw):
    return struct.unpack_from("<H", raw, 9)[0]


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def build_event(ev_id, actions):
    body = struct.pack("<I", ev_id) + _varint(len(actions)) + b"".join(struct.pack("<I", a) for a in actions)
    return bytes([HIRC_EVENT]) + struct.pack("<I", len(body)) + body


def _assemble(chs, hirc_body, replace=None):
    out = bytearray()
    for tag, body in chs:
        if tag == b"HIRC":
            body = hirc_body
        elif replace and tag in replace:
            body = replace[tag]
        out += tag + struct.pack("<I", len(body)) + body
    return bytes(out)


def _same_version(g, m):
    if struct.unpack_from("<I", g[b"BKHD"], 0)[0] != struct.unpack_from("<I", m[b"BKHD"], 0)[0]:
        raise ValueError("bank version mismatch between game and mod bank")


def validate_order(bank):
    """Number of events that reference an action which is missing or defined AFTER the event."""
    objs = hirc_objects(dict(chunks(bank))[b"HIRC"])
    pos = {i: k for k, (_, i, _) in enumerate(objs)}
    return sum(1 for k, (t, _, r) in enumerate(objs) if t == HIRC_EVENT
               for a in event_actions(r) if a not in pos or pos[a] > k)


# ---------------------------------------------------------------- extend (append actions to game events)
def extend(game, mod, mapping, drop_play=()):
    """Append the actions of mod helper events to EXISTING game events.

    mapping   {game_event_name: [mod_event_name, ...]}  (the game's own actions are kept)
    drop_play game events whose original Play actions are removed first (their sound is replaced)
    Mod objects not already in the game bank are inserted at the START of the HIRC; the mod's helper
    events themselves are not copied. Returns (bank_bytes, objects_added, events_changed).
    """
    gch, mch = chunks(game), chunks(mod)
    g, m = dict((t, b) for t, b in gch), dict((t, b) for t, b in mch)
    _same_version(g, m)
    gobj, mobj = hirc_objects(g[b"HIRC"]), hirc_objects(m[b"HIRC"])
    gids = {i for _, i, _ in gobj}
    graw = {i: r for _, i, r in gobj}
    mod_events = {i: r for t, i, r in mobj if t == HIRC_EVENT}

    clash = [i for t, i, r in mobj if t != HIRC_EVENT and i in graw and graw[i] != r]
    if clash:
        raise ValueError("mod object ID(s) %s already exist in the bank with different content (two mods "
                         "authored from the same Wwise project?)" % clash[:3])
    add = [o for o in mobj if o[0] != HIRC_EVENT and o[1] not in gids]
    new_events = {}
    for game_name, mod_names in mapping.items():
        gid = fnv(game_name)
        if gid not in gids:
            raise KeyError("event %s (%d) not in game bank" % (game_name, gid))
        acts = list(event_actions(graw[gid]))
        if game_name in drop_play:
            acts = [a for a in acts if action_type(graw[a]) != ACTION_PLAY]
        for mn in mod_names:
            mid = fnv(mn)
            if mid not in mod_events:
                raise KeyError("mod event %s (%d) not in mod bank" % (mn, mid))
            for a in event_actions(mod_events[mid]):
                if a not in acts:
                    acts.append(a)
        new_events[gid] = acts

    out_objs = list(add)
    for t, i, r in gobj:
        if t == HIRC_EVENT and i in new_events:
            r = build_event(i, new_events[i])
        out_objs.append((t, i, r))
    hirc = struct.pack("<I", len(out_objs)) + b"".join(r for _, _, r in out_objs)
    hirc_objects(hirc)  # validate
    return _assemble(gch, hirc), len(add), len(new_events)


# ---------------------------------------------------------------- merge (mod replaces same-ID game events)
def _didx(body):
    return [struct.unpack_from("<III", body, i) for i in range(0, len(body), 12)]


def merge(game, mod):
    """Graft a mod bank's HIRC objects (and any in-bank media) into a copy of a game bank.

    Game objects whose IDs also exist in the mod bank are dropped (event IDs are name hashes, so the mod's
    play_mx_mainmenu replaces the game's); actions used only by dropped events go too. Everything else is
    kept byte-for-byte. Mod objects are appended in the mod's order (children before parents).
    """
    gch, mch = chunks(game), chunks(mod)
    g, m = dict((t, b) for t, b in gch), dict((t, b) for t, b in mch)
    _same_version(g, m)
    gobj, mobj = hirc_objects(g[b"HIRC"]), hirc_objects(m[b"HIRC"])
    mod_ids = {i for _, i, _ in mobj}
    replaced = [(t, i, r) for t, i, r in gobj if i in mod_ids and t == HIRC_EVENT]
    drop = set(mod_ids)
    kept_events = [(t, i, r) for t, i, r in gobj if t == HIRC_EVENT and i not in mod_ids]
    still_used = {a for _, _, r in kept_events for a in event_actions(r)}
    for _, _, r in replaced:
        drop |= {a for a in event_actions(r) if a not in still_used}
    merged = [o for o in gobj if o[1] not in drop] + mobj
    hirc = struct.pack("<I", len(merged)) + b"".join(r for _, _, r in merged)

    gd, gdata = _didx(g.get(b"DIDX", b"")), g.get(b"DATA", b"")
    md, mdata = _didx(m.get(b"DIDX", b"")), m.get(b"DATA", b"")
    have = {e[0] for e in gd}
    data, entries = bytearray(gdata), list(gd)
    for sid, off, size in md:
        if sid in have:
            continue
        data += b"\0" * ((-len(data)) % 16)
        entries.append((sid, len(data), size))
        data += mdata[off:off + size]
    entries.sort()
    if b"DIDX" not in g and entries:
        raise ValueError("game bank has no DIDX/DATA; inserting media chunks is not implemented")
    rep = {b"DIDX": b"".join(struct.pack("<III", *e) for e in entries), b"DATA": bytes(data)}
    return _assemble(gch, hirc, rep), [i for _, i, _ in replaced]


# ---------------------------------------------------------------- replace embedded media
def codec_of(wem):
    """The format tag of a .wem file (RIFF "fmt " chunk), e.g. 0xFFFE = Wwise PCM, 0xFFFF = Wwise Vorbis."""
    if wem[:4] != b"RIFF" or wem[8:12] != b"WAVE":
        raise ValueError("not a .wem file (no RIFF/WAVE header)")
    p = 12
    while p + 8 <= len(wem):
        tag, size = wem[p:p + 4], struct.unpack_from("<I", wem, p + 4)[0]
        if tag == b"fmt " and size >= 2:
            return struct.unpack_from("<H", wem, p + 8)[0]
        p += 8 + size + (size & 1)
    raise ValueError("not a .wem file (no fmt chunk)")


def replace_media(game, replacements):
    """Swap audio embedded in a bank: {source id: new .wem bytes}. Returns new bank bytes.

    Everything that decides WHEN and HOW a sound plays (events, actions, containers, volumes, buses) is kept; only
    the DIDX/DATA entry changes, plus the "in-memory media size" of each Sound object that uses it. A replacement
    must use the same codec as the audio it replaces, because the Sound object names the codec and is not rewritten.
    Only fully embedded sounds are supported (not streamed or prefetched ones).
    """
    gch = chunks(game)
    g = dict((t, b) for t, b in gch)
    if b"DIDX" not in g or b"DATA" not in g:
        raise ValueError("this bank has no embedded media to replace")
    entries, data = _didx(g[b"DIDX"]), memoryview(g[b"DATA"])
    where = {sid: (off, size) for sid, off, size in entries}
    missing = sorted(set(replacements) - set(where))
    if missing:
        raise KeyError("media %s not embedded in the game bank (did the game update?)" % missing[:5])
    for sid, wem in replacements.items():
        off, size = where[sid]
        old, new = codec_of(bytes(data[off:off + min(size, 4096)])), codec_of(wem)
        if old != new:
            raise ValueError("media %d: replacement codec 0x%04X differs from the game's 0x%04X" % (sid, new, old))

    objs, used = [], set()
    for t, i, r in hirc_objects(g[b"HIRC"]):
        if t == HIRC_SOUND and len(r) >= 22:
            # header(5) id(4) plugin(4) stream type(1) source id(4) in-memory media size(4)
            stream, sid = struct.unpack_from("<BI", r, 13)
            if sid in replacements:
                if stream != 0:
                    raise ValueError("media %d is streamed; only embedded sounds can be replaced" % sid)
                r = r[:18] + struct.pack("<I", len(replacements[sid])) + r[22:]
                used.add(sid)
        objs.append((t, i, r))
    unused = sorted(set(replacements) - used)
    if unused:
        raise ValueError("media %s is not used by any Sound object in this bank" % unused[:5])

    out, new_entries = bytearray(), {}
    for sid, off, size in sorted(entries, key=lambda e: e[1]):     # the bank's own order, 16-byte aligned
        out += b"\0" * (-len(out) % 16)
        blob = replacements[sid] if sid in replacements else data[off:off + size]
        new_entries[sid] = (len(out), len(blob))
        out += blob
    didx = b"".join(struct.pack("<III", sid, *new_entries[sid]) for sid, _o, _s in entries)
    hirc = struct.pack("<I", len(objs)) + b"".join(r for _, _, r in objs)
    return _assemble(gch, hirc, {b"DIDX": didx, b"DATA": bytes(out)})


# ---------------------------------------------------------------- volume
MUSIC_NODES = (10, 12, 13)          # music segment, music switch container, music playlist container
PROP_VOLUME = 0


def _node_params(raw):
    """(parent id, offset of the property count) of a v134 music node. Layout: header(5) id(4) flags(1)
    overrideFx(1) numFx(1) attachment(1) bus(4) parent(4) bits(1) then the property bundle."""
    if raw[11] != 0:
        raise ValueError("volume change is not implemented for music objects with effects")
    return struct.unpack_from("<I", raw, 17)[0], 22


def adjust_volume(bank, db):
    """Add `db` decibels to the top-level music objects of a MOD bank (children inherit it). Returns new bytes.
    Meant for banks that hold only the mod's own objects, before they are merged into a game bank."""
    if not db:
        return bank
    chs = chunks(bank)
    objs = hirc_objects(dict(chs)[b"HIRC"])
    music = {i for t, i, _ in objs if t in MUSIC_NODES}
    out, changed = [], 0
    for t, i, r in objs:
        if t in MUSIC_NODES:
            parent, at = _node_params(r)
            if parent not in music:                           # a root: its volume covers everything under it
                n = r[at]
                ids = list(r[at + 1:at + 1 + n])
                values = bytearray(r[at + 1 + n:at + 1 + 5 * n])
                if PROP_VOLUME in ids:
                    k = 4 * ids.index(PROP_VOLUME)
                    struct.pack_into("<f", values, k, struct.unpack_from("<f", values, k)[0] + db)
                else:                                         # 0 dB is left out by Wwise: add the property
                    ids.insert(0, PROP_VOLUME)
                    values[0:0] = struct.pack("<f", db)
                body = r[5:at] + bytes([len(ids)]) + bytes(ids) + bytes(values) + r[at + 1 + 5 * n:]
                r = bytes([t]) + struct.pack("<I", len(body)) + body
                changed += 1
        out.append(r)
    if not changed:
        raise ValueError("this mod bank has no music objects whose volume could be changed")
    hirc = struct.pack("<I", len(out)) + b"".join(out)
    hirc_objects(hirc)  # validate
    return _assemble(chs, hirc)


# ---------------------------------------------------------------- music playlists
REC = struct.Struct("<IIIIhhhIHBB")  # AkMusicRanSeqPlaylistItem, 30 bytes


def _hirc_span(d):
    p = 0
    while p + 8 <= len(d):
        tag, size = d[p:p + 4], struct.unpack_from("<I", d, p + 4)[0]
        if tag == b"HIRC":
            return p + 8, size
        p += 8 + size
    raise ValueError("no HIRC chunk")


def _find_playlists(b, lo, hi):
    for off in range(lo, hi - REC.size * 3):
        seg, _id, n, rs, *_ = REC.unpack_from(b, off)
        if seg != 0 or not (2 <= n <= 32) or rs > 3:
            continue
        ok = True
        for k in range(1, n + 1):
            cs, _cid, cn, crs, *_ = REC.unpack_from(b, off + REC.size * k)
            if cs == 0 or cn != 0 or crs != 0xFFFFFFFF:
                ok = False
                break
        if ok:
            yield off, n


def rotate_playlists(bank, last, forced=None, rng=None):
    """Rotate every multi-track Music Playlist so it starts on a different track.

    Wwise's random generator starts from a fixed seed, so a 'random' playlist always opens with the same
    track. A random-continuous playlist becomes an in-order loop; step playlists keep their type (the rotation
    picks where the cycle starts). `last` ({signature: start index}) is updated so the start changes between
    launches. Returns (new_bank_bytes, [(n_tracks, start, [segment ids in new order])]).
    """
    import random
    rng = rng or random
    b = bytearray(bank)
    lo, size = _hirc_span(bank)
    report = []
    for roff, n in list(_find_playlists(b, lo, lo + size)):
        kids = [bytes(b[roff + REC.size * k: roff + REC.size * (k + 1)]) for k in range(1, n + 1)]
        ids = [struct.unpack_from("<I", k, 0)[0] for k in kids]
        sig = "-".join(str(i) for i in sorted(ids))
        if forced is not None:
            start = forced % n
        else:
            choices = [i for i in range(n) if i != last.get(sig)] or list(range(n))
            start = rng.choice(choices)
        kids = kids[start:] + kids[:start]
        for k, rec in enumerate(kids, 1):
            b[roff + REC.size * k: roff + REC.size * (k + 1)] = rec
        root = list(REC.unpack_from(b, roff))
        if root[3] == 2:  # ContinuousRandom -> ContinuousSequence
            root[3], root[10] = 0, 0
            REC.pack_into(b, roff, *root)
        last[sig] = start
        report.append((n, start, [struct.unpack_from("<I", k, 0)[0] for k in kids]))
    return bytes(b), report
