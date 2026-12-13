"""Unit tests (no game needed):  python -m unittest discover -s tests -v   (run from mod-manager/)"""
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["SGMM_HOME"] = tempfile.mkdtemp(prefix="sgmm_test_")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quiet  # noqa: E402
quiet.go_quiet()                                  # no windows on your screen, no stolen keyboard

from sgmm import catalog, cli, compose, exepatch, hirc, paks, state  # noqa: E402


# ---------------------------------------------------------------- synthetic banks
def action(aid, atype=hirc.ACTION_PLAY, target=1):
    body = struct.pack("<IHI", aid, atype, target) + b"\0" * 4
    return bytes([hirc.HIRC_ACTION]) + struct.pack("<I", len(body)) + body


def other(oid, payload=b"\0" * 8, typ=2):
    body = struct.pack("<I", oid) + payload
    return bytes([typ]) + struct.pack("<I", len(body)) + body


def bank(objs, media=b""):
    hirc_body = struct.pack("<I", len(objs)) + b"".join(objs)
    chs = [(b"BKHD", struct.pack("<I", 134) + b"\0" * 20), (b"DATA", media), (b"HIRC", hirc_body)]
    return b"".join(t + struct.pack("<I", len(b)) + b for t, b in chs)


def ids(b):
    return [(t, i) for t, i, _ in hirc.hirc_objects(dict(hirc.chunks(b))[b"HIRC"])]


def actions_of(b, name):
    for t, i, r in hirc.hirc_objects(dict(hirc.chunks(b))[b"HIRC"]):
        if t == hirc.HIRC_EVENT and i == hirc.fnv(name):
            return hirc.event_actions(r)


GAME = bank([action(10), action(11, 0x0102), hirc.build_event(hirc.fnv("play_x"), [10, 11]),
             hirc.build_event(hirc.fnv("stop_x"), [11])], media=b"VOICEDATA")
MOD = bank([other(500, typ=13), action(900, target=500), action(901, 0x0102, 500),
            hirc.build_event(hirc.fnv("mod_a"), [900]), hirc.build_event(hirc.fnv("mod_b"), [901])])


class Hirc(unittest.TestCase):
    def test_fnv_matches_wwise(self):
        self.assertEqual(hirc.fnv("play_mx_mainmenu"), 1924038202)
        self.assertEqual(hirc.fnv("PLAY_VX_GAMESTARTS"), 274358766)  # case-insensitive

    def test_extend_appends_and_places_objects_first(self):
        out, added, changed = hirc.extend(GAME, MOD, {"play_x": ["mod_a"], "stop_x": ["mod_b"]})
        self.assertEqual((added, changed), (3, 2))
        self.assertEqual(actions_of(out, "play_x"), [10, 11, 900])      # game's own actions kept
        self.assertEqual(actions_of(out, "stop_x"), [11, 901])
        self.assertEqual(hirc.validate_order(out), 0)
        self.assertEqual([t for t, _ in ids(out)][:3], [13, 3, 3])      # mod objects before the game's
        self.assertEqual(dict(hirc.chunks(out))[b"DATA"], b"VOICEDATA")  # media untouched
        self.assertGreater(hirc.validate_order(  # the bug we hit: objects appended AFTER events
            bank([hirc.build_event(hirc.fnv("e"), [900]), action(900)])), 0)

    def test_drop_play_replaces_the_original_sound(self):
        out, _, _ = hirc.extend(GAME, MOD, {"play_x": ["mod_a"]}, drop_play=("play_x",))
        self.assertEqual(actions_of(out, "play_x"), [11, 900])           # Play(10) gone, Stop(11) kept

    def test_extend_unknown_event_fails(self):
        with self.assertRaises(KeyError):
            hirc.extend(GAME, MOD, {"nope": ["mod_a"]})
        with self.assertRaises(KeyError):
            hirc.extend(GAME, MOD, {"play_x": ["nope"]})

    def test_merge_replaces_same_id_events(self):
        mod = bank([action(950), hirc.build_event(hirc.fnv("play_x"), [950])])
        out, replaced = hirc.merge(GAME, mod)
        self.assertEqual(replaced, [hirc.fnv("play_x")])
        self.assertEqual(actions_of(out, "play_x"), [950])
        self.assertEqual(actions_of(out, "stop_x"), [11])
        self.assertNotIn((3, 10), ids(out))                              # orphaned action dropped
        self.assertIn((3, 11), ids(out))                                 # still used by stop_x

    def test_rotate_changes_start_and_keeps_all_tracks(self):
        def rec(seg, n, rs):
            return hirc.REC.pack(seg, 7, n, rs, 1, 0, 0, 50000, 0, 0, 0)
        playlist = rec(0, 4, 2) + b"".join(rec(s, 0, 0xFFFFFFFF) for s in (101, 102, 103, 104))
        b = bank([other(1, payload=b"\1" * 6 + playlist + b"\2" * 6, typ=13)])
        last = {}
        seen = set()
        for _ in range(30):
            out, rep = hirc.rotate_playlists(b, last)
            self.assertEqual(sorted(rep[0][2]), [101, 102, 103, 104])
            seen.add(rep[0][2][0])
        self.assertGreater(len(seen), 1)
        out, rep = hirc.rotate_playlists(b, {}, forced=2)
        self.assertEqual(rep[0][2], [103, 104, 101, 102])


def wem(payload, codec=0xFFFE):
    fmt = struct.pack("<HHIIHH", codec, 2, 36000, 144000, 4, 16)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(body)) + body


def sound(oid, source, size, stream=0):
    return other(oid, struct.pack("<IBII", 0x00010001, stream, source, size) + b"\x01rest-of-object")


def media_bank(media, streamed=()):
    """A bank embedding {source id: wem}, with one Sound object per source and one event."""
    data, didx, sounds = bytearray(), b"", []
    for n, (sid, blob) in enumerate(media.items()):
        data += b"\0" * (-len(data) % 16)
        didx += struct.pack("<III", sid, len(data), len(blob))
        data += blob
        sounds.append(sound(100 + n, sid, len(blob), stream=1 if sid in streamed else 0))
    objs = sounds + [action(10, target=100), hirc.build_event(hirc.fnv("play_x"), [10])]
    chs = [(b"BKHD", struct.pack("<I", 134) + b"\0" * 20), (b"DIDX", didx), (b"DATA", bytes(data)),
           (b"HIRC", struct.pack("<I", len(objs)) + b"".join(objs))]
    return b"".join(t + struct.pack("<I", len(b)) + b for t, b in chs)


def embedded(b):
    """{source id: wem} as the bank's index describes it, and {source id: size written in its Sound object}."""
    c = dict(hirc.chunks(b))
    media = {sid: c[b"DATA"][off:off + size] for sid, off, size in hirc._didx(c[b"DIDX"])}
    sizes = {struct.unpack_from("<I", r, 14)[0]: struct.unpack_from("<I", r, 18)[0]
             for t, _, r in hirc.hirc_objects(c[b"HIRC"]) if t == hirc.HIRC_SOUND}
    return media, sizes


class ReplaceMedia(unittest.TestCase):
    ORIG = {7: wem(b"a" * 41), 8: wem(b"b" * 100), 9: wem(b"c" * 7)}

    def test_swaps_one_sound_and_leaves_the_rest_alone(self):
        game, new = media_bank(self.ORIG), wem(b"Z" * 333)
        out = hirc.replace_media(game, {8: new})
        media, sizes = embedded(out)
        self.assertEqual(media, {7: self.ORIG[7], 8: new, 9: self.ORIG[9]})
        self.assertEqual(sizes, {7: len(self.ORIG[7]), 8: len(new), 9: len(self.ORIG[9])})
        self.assertTrue(all(off % 16 == 0 for _, off, _ in hirc._didx(dict(hirc.chunks(out))[b"DIDX"])))
        self.assertEqual(actions_of(out, "play_x"), [10])
        self.assertEqual(ids(out), ids(game))
        self.assertEqual(dict(hirc.chunks(out))[b"BKHD"], dict(hirc.chunks(game))[b"BKHD"])
        self.assertEqual(hirc.replace_media(out, {8: self.ORIG[8]}), game)       # and back, byte for byte

    def test_refuses_what_it_cannot_do_safely(self):
        game = media_bank(self.ORIG, streamed=(9,))
        with self.assertRaises(KeyError):
            hirc.replace_media(game, {1234: wem(b"x")})                          # not in this bank
        with self.assertRaises(ValueError):
            hirc.replace_media(game, {7: wem(b"x", codec=0xFFFF)})               # other codec
        with self.assertRaises(ValueError):
            hirc.replace_media(game, {7: b"not audio at all"})
        with self.assertRaises(ValueError):
            hirc.replace_media(game, {9: wem(b"x")})                             # streamed sound
        with self.assertRaises(ValueError):
            hirc.replace_media(GAME, {7: wem(b"x")})                             # bank without embedded media

    def test_two_mods_replacing_one_sound_conflict_and_paths_stay_inside_the_mod(self):
        op = lambda rel: {"op": "bank_media", "bank": "Windows/SB_X.bnk", "replace": {"7": rel}}
        found = compose._media_replacements([("a", "/a", op("voice/7.wem"))])
        self.assertEqual(found, {"Windows/SB_X.bnk": {7: ("a", "/a", "voice/7.wem")}})
        with self.assertRaises(compose.ComposeError):
            compose._media_replacements([("a", "/a", op("v.wem")), ("b", "/b", op("v.wem"))])
        for bad in ("../7.wem", "C:/7.wem", "/etc/7.wem"):
            with self.assertRaises(compose.ComposeError):
                compose._media_replacements([("a", "/a", op(bad))])


class Compose(unittest.TestCase):
    def test_when(self):
        w = {"option": "m", "min": 1, "max": 7}
        self.assertTrue(compose.when_ok(w, {"m": 6}))
        self.assertTrue(compose.when_ok(w, {"m": 7}))
        self.assertFalse(compose.when_ok(w, {"m": 8}))
        self.assertFalse(compose.when_ok(w, {"m": 0}))
        self.assertFalse(compose.when_ok(w, {}))
        self.assertTrue(compose.when_ok(None, {}))
        self.assertTrue(compose.when_ok([{"option": "a", "eq": "x"}, {"option": "m", "min": 1}], {"a": "x", "m": 3}))


class ExePatch(unittest.TestCase):
    def fake_exe(self, patched=False, junk=False):
        p = os.path.join(tempfile.mkdtemp(), "x.exe")
        with open(p, "wb") as f:
            f.truncate(max(exepatch.SITES) + 16)
            for o in exepatch.SITES:
                f.seek(o)
                f.write(b"\x12\x34" if junk else (exepatch.PATCHED if patched else exepatch.ORIG))
        return p

    def test_refuses_unknown_build_and_unknown_bytes(self):
        p = self.fake_exe()
        self.assertEqual(exepatch.state(p), "original")
        with self.assertRaises(RuntimeError):   # hash not in KNOWN_BUILDS
            exepatch.apply(p)
        self.assertEqual(exepatch.state(p), "original")
        self.assertEqual(exepatch.state(self.fake_exe(junk=True)), "unknown")
        with self.assertRaises(RuntimeError):
            exepatch.apply(self.fake_exe(junk=True))

    def test_apply_revert_roundtrip_on_known_build(self):
        p = self.fake_exe()
        exepatch.KNOWN_BUILDS[exepatch.sha256(p)] = "test"
        try:
            self.assertEqual(exepatch.apply(p), "patched")
            self.assertEqual(exepatch.state(p), "patched")
            self.assertEqual(exepatch.revert(p), "reverted")
            self.assertEqual(exepatch.state(p), "original")
        finally:
            exepatch.KNOWN_BUILDS.pop(exepatch.sha256(p), None)


class Packages(unittest.TestCase):
    def make_zip(self, content=b"audio", sha=None, name="media/a.wem", extra=None):
        d = tempfile.mkdtemp()
        man = {"schema": 1, "id": "t", "name": "T", "version": "1.0", "ops": [],
               "files": [{"path": name, "size": len(content), "sha256": sha or hashlib.sha256(content).hexdigest()}]}
        z = os.path.join(d, "t.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("mod.json", json.dumps(man))
            zf.writestr(name, content)
            for n, c in (extra or {}).items():
                zf.writestr(n, c)
        return z

    def test_good_package_installs(self):
        s = state.load()
        mid = catalog.install_package(self.make_zip(), s)
        self.assertEqual(mid, "t")
        self.assertTrue(os.path.isfile(os.path.join(s["installed"]["t"]["dir"], "media", "a.wem")))

    def test_tampered_file_is_rejected(self):
        with self.assertRaises(ValueError):
            catalog.install_package(self.make_zip(sha="0" * 64), state.load())

    def test_path_traversal_is_rejected(self):
        with self.assertRaises(ValueError):
            catalog.install_package(self.make_zip(extra={"../evil.txt": "x"}), state.load())


    def test_install_from_direct_url(self):
        import pathlib
        z = self.make_zip()
        s = state.load()
        s["installed"].pop("t", None)
        mid = catalog.install(pathlib.Path(z).as_uri(), s)            # file:///.../t.zip, same code path as https://
        self.assertEqual(mid, "t")
        self.assertIn("t", s["installed"])

    def test_download_checksum(self):
        src = self.make_zip()
        dst = os.path.join(tempfile.mkdtemp(), "o.zip")
        catalog.download(src, dst, catalog.sha256_file(src))
        with self.assertRaises(ValueError):
            catalog.download(src, dst, "f" * 64)


class Stacking(unittest.TestCase):
    """Priority + slot arbitration (compose.active_ops / compose.compose) on synthetic banks."""
    WW = "PortalWars/Content/WwiseAudio/"

    def setUp(self):
        self.base = tempfile.mkdtemp()
        for rel, evs in (("Windows/SB_Lobby.bnk", ("play_lobby", "stop_lobby")), ("Windows/SB_Menu.bnk", ("play_menu",))):
            objs = [action(10 + i) for i in range(len(evs))] +                    [hirc.build_event(hirc.fnv(e), [10 + i]) for i, e in enumerate(evs)]
            dst = os.path.join(self.base, *(self.WW + rel).split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            open(dst, "wb").write(bank(objs))
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={})

    def provider(self, rels):
        return {r: os.path.join(self.base, *r.split("/")) for r in rels}

    def mod(self, mid, ops_spec, banks, opts=None):
        """ops_spec: list of (bank, mapping, slot|None, drop_play); banks: {bank_name: bytes}"""
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "banks"))
        for n, b in banks.items():
            open(os.path.join(d, "banks", n), "wb").write(b)
        ops = []
        for bnk, mp, slot, drop in ops_spec:
            op = {"op": "bank_extend", "bank": bnk, "mod_bank": "banks/" + bnk.split("/")[-1], "map": mp}
            if slot:
                op["slot"] = slot
            if drop:
                op["drop_play"] = drop
            ops.append(op)
        json.dump({"schema": 1, "id": mid, "name": mid, "version": "1", "ops": ops, "options": opts or {}},
                  open(os.path.join(d, "mod.json"), "w"))
        catalog.install_folder(d, self.s)
        self.s["priority"][mid] = state.next_priority(self.s)
        self.s["enabled"].append(mid)

    def mod_banks(self, tag, base_id):
        # a mod bank with one container-ish object, a Play action, and a helper event per game event
        def mb(evname):
            return bank([other(base_id, typ=13), action(base_id + 1, target=base_id),
                         hirc.build_event(hirc.fnv(evname), [base_id + 1])])
        return {"SB_Lobby.bnk": mb(tag + "_lobby"), "SB_Menu.bnk": mb(tag + "_menu")}

    def result(self, rel, event):
        pak, rep = compose.compose(None, self.s, {}, lambda m: None, rotate=False, base_provider=self.provider)
        b = open(os.path.join(paths_stage(), *(self.WW + rel).split("/")), "rb").read()
        return actions_of(b, event), rep

    def test_higher_priority_wins_a_slot_but_lower_keeps_the_rest(self):
        self.mod("low", [("Windows/SB_Lobby.bnk", {"play_lobby": ["low_lobby"]}, "music.lobby", ["play_lobby"]),
                         ("Windows/SB_Menu.bnk", {"play_menu": ["low_menu"]}, "music.menu", None)],
                 self.mod_banks("low", 1000))
        self.mod("high", [("Windows/SB_Lobby.bnk", {"play_lobby": ["high_lobby"]}, "music.lobby", ["play_lobby"])],
                 {"SB_Lobby.bnk": self.mod_banks("high", 2000)["SB_Lobby.bnk"]})
        lobby, rep = self.result("Windows/SB_Lobby.bnk", "play_lobby")
        self.assertEqual(lobby, [2001])                                  # only the high mod's action (game Play dropped)
        self.assertEqual(rep["overridden"], [("music.lobby", "low", "high")])
        menu, _ = self.result("Windows/SB_Menu.bnk", "play_menu")
        self.assertEqual(menu, [10, 1001])                               # game action + the LOW mod's menu: kept

    def test_swapping_priority_swaps_the_winner(self):
        mk = lambda t, i: self.mod(t, [("Windows/SB_Lobby.bnk", {"play_lobby": [t + "_lobby"]}, "music.lobby", ["play_lobby"])],
                                   {"SB_Lobby.bnk": self.mod_banks(t, i)["SB_Lobby.bnk"]})
        mk("a", 1000)
        mk("b", 2000)
        self.assertEqual(self.result("Windows/SB_Lobby.bnk", "play_lobby")[0], [2001])   # b is on top (installed last)
        state.move(self.s, "a", "up")
        self.assertEqual(self.result("Windows/SB_Lobby.bnk", "play_lobby")[0], [1001])

    def test_unslotted_ops_all_apply(self):
        for t, i in (("a", 1000), ("b", 2000)):
            self.mod(t, [("Windows/SB_Lobby.bnk", {"stop_lobby": [t + "_lobby"]}, None, None)],
                     {"SB_Lobby.bnk": self.mod_banks(t, i)["SB_Lobby.bnk"]})
        acts, rep = self.result("Windows/SB_Lobby.bnk", "stop_lobby")
        self.assertEqual(acts, [11, 1001, 2001])                         # both extend, in priority order
        self.assertEqual(rep["overridden"], [])

    def test_object_id_collision_is_refused(self):
        same = self.mod_banks("x", 1000)["SB_Lobby.bnk"]
        clash = bank([other(1000, payload=b"DIFFERENT", typ=13), action(1001, target=1000),
                      hirc.build_event(hirc.fnv("y_lobby"), [1001])])
        self.mod("x", [("Windows/SB_Lobby.bnk", {"play_lobby": ["x_lobby"]}, None, None)], {"SB_Lobby.bnk": same})
        self.mod("y", [("Windows/SB_Lobby.bnk", {"stop_lobby": ["y_lobby"]}, None, None)], {"SB_Lobby.bnk": clash})
        with self.assertRaises(ValueError):
            compose.compose(None, self.s, {}, lambda m: None, rotate=False, base_provider=self.provider)

    def test_priority_helpers(self):
        s = {"installed": {"a": {}, "b": {}, "c": {}}, "priority": {"a": 1, "b": 2, "c": 3}}
        self.assertEqual(state.ranked(s), ["a", "b", "c"])
        state.move(s, "c", "down")
        self.assertEqual(state.ranked(s), ["a", "c", "b"])
        state.move(s, "a", "down")                                         # already lowest: unchanged order
        self.assertEqual(state.ranked(s), ["a", "c", "b"])
        self.assertEqual(state.next_priority(s), 4)


class Catalogs(unittest.TestCase):
    def cat(self, *ids):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "catalog.json")
        json.dump({"schema": 1, "mods": [{"id": i, "name": i, "version": "1", "description": "",
                                          "package": {"url": i + ".zip", "sha256": "0" * 64}} for i in ids]}, open(p, "w"))
        return p

    def test_extra_catalogs_merge_first_wins_and_bad_ones_are_skipped(self):
        a, b = self.cat("one", "two"), self.cat("two", "three")
        errs = []
        c = catalog.fetch_catalog({"catalog_url": a, "extra_catalogs": [b, os.path.join(tempfile.mkdtemp(), "nope.json")]}, errs)
        self.assertEqual([m["id"] for m in c["mods"]], ["one", "two", "three"])
        self.assertEqual(c["mods"][1]["_catalog"], a)                      # 'two' came from the first catalog
        self.assertEqual(len(errs), 1)                                     # the unreachable one was reported, not fatal
        with self.assertRaises(Exception):                                 # the main catalog must work
            catalog.fetch_catalog({"catalog_url": os.path.join(tempfile.mkdtemp(), "nope.json"), "extra_catalogs": []})


class ApplyGuards(unittest.TestCase):
    """Removing mods must work even while the old standalone pak is present; deploying must not."""

    def setUp(self):
        self.game = tempfile.mkdtemp()
        self.paks = os.path.join(self.game, "PortalWars", "Content", "Paks")
        os.makedirs(self.paks)
        self.legacy = os.path.join(self.paks, compose.LEGACY_PAK)
        open(self.legacy, "wb").write(b"old")
        open(os.path.join(self.paks, compose.PAK_NAME), "wb").write(b"ours")

    def test_removing_the_last_mod_is_not_blocked_by_the_legacy_pak(self):
        s = {"installed": {}, "enabled": [], "options": {}, "deployed": {"x": 1}, "rotation": {}, "priority": {}}
        logs = []
        compose.apply(self.game, s, {}, logs.append)
        self.assertFalse(os.path.exists(os.path.join(self.paks, compose.PAK_NAME)))   # our pak removed
        self.assertTrue(os.path.exists(self.legacy))                                  # the legacy pak is left alone
        self.assertEqual(s["deployed"], {})
        self.assertTrue(any("old standalone" in m for m in logs))                    # but the user is told about it

    def test_deploying_with_the_legacy_pak_present_is_refused_with_a_usable_message(self):
        d = tempfile.mkdtemp()
        json.dump({"schema": 1, "id": "m", "name": "m", "version": "1",
                   "ops": [{"op": "overlay", "from": "overlay"}]}, open(os.path.join(d, "mod.json"), "w"))
        s = state.load()
        s.update(installed={}, enabled=[], priority={})
        catalog.install_folder(d, s)
        s["enabled"] = ["m"]
        with self.assertRaises(compose.ComposeError) as cm:
            compose.apply(self.game, s, {}, lambda m: None)
        self.assertIn("Remove it", str(cm.exception))


class QuickRestartApply(unittest.TestCase):
    """Meridian's quick restart applies before the game starts again; the Steam launch that follows must not compose
    a second time (meridian/docs/RESTART_AND_HOTLOAD.md, tier 0)."""

    def setUp(self):
        from unittest import mock
        self.game = tempfile.mkdtemp()
        self.paks = os.path.join(self.game, "PortalWars", "Content", "Paks")
        os.makedirs(self.paks)
        open(os.path.join(self.paks, "pakchunk0-WindowsNoEditor.pak"), "wb").write(b"game")
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "overlay", "PortalWars"))
        open(os.path.join(d, "overlay", "PortalWars", "a.txt"), "w").write("mod file")
        json.dump({"schema": 1, "id": "qr", "name": "QR", "version": "1",
                   "options": {"loud": {"type": "bool", "default": False}},
                   "ops": [{"op": "overlay", "from": "overlay"}]}, open(os.path.join(d, "mod.json"), "w"))
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={}, deployed={}, scripts=[])
        catalog.install_folder(d, self.s)
        self.s["enabled"] = ["qr"]
        self.composed = mock.patch.object(compose, "compose", wraps=compose.compose)
        self.calls = self.composed.start()
        self.addCleanup(self.composed.stop)

    def apply(self, **kw):
        return compose.apply(self.game, self.s, {}, lambda m: None, **kw)

    def test_the_launch_right_after_a_fresh_apply_skips_the_work_once(self):
        self.apply()
        self.assertEqual(self.s["deployed"]["size"], os.path.getsize(compose.deployed_path(self.game)))
        compose.mark_fresh(self.s)
        self.assertTrue(self.apply(reuse_fresh=True).get("reused"))
        self.assertEqual(self.calls.call_count, 1)                         # composed once, not twice
        self.assertNotIn("fresh_until", self.s["deployed"])
        self.assertFalse(self.apply(reuse_fresh=True).get("reused"))       # only once: later launches apply as usual
        self.assertEqual(self.calls.call_count, 2)

    def test_without_the_mark_or_with_any_change_it_applies_as_usual(self):
        self.apply()
        self.assertFalse(self.apply(reuse_fresh=True).get("reused"))       # a normal launch: not marked fresh
        compose.mark_fresh(self.s)
        self.s["options"]["qr"] = {"loud": True}                            # the player changed an option since
        self.assertFalse(self.apply(reuse_fresh=True).get("reused"))
        compose.mark_fresh(self.s)
        os.remove(compose.deployed_path(self.game))                         # e.g. Steam verified the game files
        self.assertFalse(self.apply(reuse_fresh=True).get("reused"))
        self.assertTrue(os.path.isfile(compose.deployed_path(self.game)))  # and it was put back
        compose.mark_fresh(self.s, seconds=-1)                              # marked too long ago
        self.assertFalse(self.apply(reuse_fresh=True).get("reused"))
        compose.mark_fresh(self.s)
        self.assertFalse(self.apply().get("reused"))                        # only the launch path may skip

    def test_prepare_composes_while_the_game_runs_without_touching_its_folder(self):
        pak = compose.deployed_path(self.game)
        compose.prepare(self.game, self.s, {}, lambda m: None)
        self.assertFalse(os.path.exists(pak))                               # the game folder is untouched
        self.assertTrue(os.path.isfile(compose.prepared_path()))
        self.assertEqual(self.calls.call_count, 1)
        report = compose.deploy_prepared(self.game, self.s, {}, lambda m: None)
        self.assertTrue(report.get("prepared"))
        self.assertTrue(os.path.isfile(pak))
        self.assertEqual(self.calls.call_count, 1)                          # deploying was a copy, not a compose
        self.assertNotIn("prepared", self.s)
        self.assertFalse(os.path.exists(compose.prepared_path()))
        self.assertEqual(self.s["deployed"]["inputs"], compose.inputs_key(self.game, self.s))
        compose.mark_fresh(self.s)                                          # what cli.do_deploy_prepared does
        self.assertTrue(self.apply(reuse_fresh=True).get("reused"))         # so the Steam launch skips it

    def test_a_change_after_preparing_falls_back_to_a_normal_apply(self):
        compose.prepare(self.game, self.s, {}, lambda m: None)
        self.s["options"]["qr"] = {"loud": True}                            # changed while waiting for the game
        report = compose.deploy_prepared(self.game, self.s, {}, lambda m: None)
        self.assertFalse(report.get("prepared"))
        self.assertEqual(self.calls.call_count, 2)                          # composed again, with the change
        self.assertFalse(os.path.exists(compose.prepared_path()))
        self.assertEqual(self.s["deployed"]["inputs"], compose.inputs_key(self.game, self.s))
        self.assertFalse(compose.deploy_prepared(self.game, self.s, {}, lambda m: None).get("prepared"))


class Hardening(unittest.TestCase):
    def package(self, version, content=b"x", listed=None):
        import hashlib
        zp = os.path.join(tempfile.mkdtemp(), "h.zip")
        man = {"schema": 1, "id": "hard", "name": "H", "version": version, "ops": [],
               "files": [{"path": "a.bin", "sha256": hashlib.sha256(listed or content).hexdigest()}]}
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("mod.json", json.dumps(man))
            z.writestr("a.bin", content)
        return zp

    def fresh(self):
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={}, deployed={})
        return s

    def test_installing_a_package_over_a_linked_mod_keeps_the_authors_folder(self):
        d = tempfile.mkdtemp()
        json.dump({"schema": 1, "id": "hard", "name": "H", "version": "0"}, open(os.path.join(d, "mod.json"), "w"))
        s = self.fresh()
        catalog.install_folder(d, s)
        catalog.install_package(self.package("1"), s)
        self.assertTrue(os.path.isfile(os.path.join(d, "mod.json")))

    def test_a_bad_version_cannot_escape_the_mods_folder(self):
        for bad in ("..", "../..", "..\\x", "", "a/b"):
            with self.assertRaises(ValueError):
                catalog.install_package(self.package(bad), self.fresh())

    def test_a_failed_reinstall_keeps_the_working_copy(self):
        s = self.fresh()
        catalog.install_package(self.package("1", b"good"), s)
        with self.assertRaises(ValueError):
            catalog.install_package(self.package("1", b"corrupt", listed=b"other"), s)
        with open(os.path.join(s["installed"]["hard"]["dir"], "a.bin"), "rb") as f:
            self.assertEqual(f.read(), b"good")

    def test_a_lost_patch_removes_our_pak(self):
        from sgmm import paths
        game = tempfile.mkdtemp()
        os.makedirs(paths.paks_dir(game))
        os.makedirs(os.path.dirname(paths.exe_path(game)))
        open(paths.exe_path(game), "wb").close()                 # not patched (as after a game update)
        pak = compose.deployed_path(game)
        open(pak, "wb").write(b"ours")
        d = tempfile.mkdtemp()
        json.dump({"schema": 1, "id": "m", "name": "m", "version": "1", "requires": ["unsigned-paks"],
                   "ops": [{"op": "overlay", "from": "overlay"}]}, open(os.path.join(d, "mod.json"), "w"))
        s = self.fresh()
        catalog.install_folder(d, s)
        s["enabled"] = ["m"]
        s["deployed"] = {"pak": pak}
        with self.assertRaises(compose.ComposeError):
            compose.apply(game, s, {}, lambda m: None)
        self.assertFalse(os.path.exists(pak))
        self.assertEqual(s["deployed"], {})

    def test_the_game_starts_even_when_applying_fails(self):
        from unittest import mock
        with mock.patch.object(cli, "do_apply", side_effect=SystemExit("Splitgate not found")), \
                mock.patch.object(cli.subprocess, "call", return_value=0) as call:
            self.assertEqual(cli.do_launch(["game.exe"], lambda m: None), 0)
        call.assert_called_once()


class Updates(unittest.TestCase):
    def test_only_newer_versions_of_unlinked_mods_are_offered(self):
        self.assertTrue(catalog.newer("1.10.0", "1.9.2"))
        self.assertFalse(catalog.newer("1.0", "1.0.0"))
        self.assertFalse(catalog.newer("1.0.0", "1.1.0"))
        s = {"installed": {"old": {"version": "1.0"}, "same": {"version": "2"}, "ahead": {"version": "3"},
                           "dev": {"version": "1", "linked": True}}, "priority": {}}
        remote = {m: {"version": "2"} for m in list(s["installed"]) + ["not-installed"]}
        self.assertEqual(catalog.updates(s, remote), ["old"])

    def test_update_all_continues_past_a_failure_and_keeps_disabled_mods_off(self):
        def zipped(mid):
            zp = os.path.join(tempfile.mkdtemp(), mid + ".zip")
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("mod.json", json.dumps({"schema": 1, "id": mid, "name": mid, "version": "2", "ops": []}))
            return zp
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        s["installed"]["off"] = {"version": "1", "dir": tempfile.mkdtemp()}
        state.save(s)
        packages = {"off": zipped("off")}
        real = catalog.install

        def fake(spec, st, cfg=None):
            return real(packages[spec], st, cfg)             # "broken" has no package: raises KeyError
        from unittest import mock
        with mock.patch.object(catalog, "install", fake):
            warning = cli.do_update_all(["broken", "off"], lambda m: None)
            with self.assertRaises(RuntimeError):
                cli.do_update_all(["broken"], lambda m: None)
        s = state.load()
        self.assertEqual(s["installed"]["off"]["version"], "2")
        self.assertNotIn("off", s["enabled"])
        self.assertIn("broken", warning)

    def test_a_missing_mod_folder_is_explained(self):
        s = {"installed": {"gone": {"dir": os.path.join(tempfile.mkdtemp(), "nope")}}}
        with self.assertRaises(RuntimeError) as cm:
            state.manifest(s, "gone")
        self.assertIn("moved or renamed", str(cm.exception))


class SteamLauncher(unittest.TestCase):
    """Runs the real compiled launcher against fake files (no message boxes, no real game)."""

    @classmethod
    def setUpClass(cls):
        import shutil as sh
        import subprocess
        if os.name != "nt":
            raise unittest.SkipTest("the Windows launcher (tests/test_linux.py covers the Linux one)")
        if not sh.which("go"):
            raise unittest.SkipTest("Go is not installed")
        cls.build = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.build, "sgmm-launcher.exe")
        subprocess.run(["go", "build", "-o", cls.exe, "."], check=True,
                       cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "launcher"))

    def setUp(self):
        from sgmm import launcher, paths
        self.launcher, self.paths = launcher, paths
        self.dir, self.game = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.makedirs(paths.paks_dir(self.game))
        os.makedirs(os.path.dirname(paths.exe_path(self.game)))
        self.pak = compose.deployed_path(self.game)
        open(self.pak, "wb").write(b"ours")
        self.patch_exe(exepatch.PATCHED)
        self.env = dict(os.environ, SGMM_LAUNCHER_QUIET="1")
        self.exe_copy = os.path.join(self.dir, "sgmm-launcher.exe")
        shutil.copy2(self.exe, self.exe_copy)

    def patch_exe(self, value):
        with open(self.paths.exe_path(self.game), "wb") as f:
            for off in exepatch.SITES:
                f.seek(off)
                f.write(value)

    def settings(self, manager):
        json.dump({"version": 1, "manager": manager, "game_dir": self.game, "exe": self.paths.EXE_REL,
                   "pak": os.path.join(self.paths.PAKS_REL, compose.PAK_NAME), "sites": exepatch.SITES,
                   "patched": exepatch.PATCHED.hex()}, open(os.path.join(self.dir, "launcher.json"), "w"))

    def play(self):
        import subprocess
        return subprocess.run([self.exe_copy, "cmd", "/c", "exit", "7"], env=self.env, timeout=60).returncode

    def log(self):
        with open(os.path.join(self.dir, "launcher.log"), encoding="utf-8") as f:
            return f.read()

    def test_runs_the_manager_then_the_game(self):
        ran = os.path.join(self.dir, "ran.txt")
        manager = os.path.join(self.dir, "fake manager.cmd")
        open(manager, "w").write('@echo %%*> "%s"\n' % ran)
        self.settings(manager)
        self.assertEqual(self.play(), 7)
        self.assertEqual(open(ran).read().strip(), "launch --")
        self.assertTrue(os.path.exists(self.pak))

    def test_a_missing_manager_still_starts_the_game_and_is_reported_once(self):
        self.settings(os.path.join(self.dir, "gone.exe"))
        self.assertEqual(self.play(), 7)
        self.assertEqual(self.play(), 7)
        self.assertEqual(self.log().count("message: The mod manager is no longer at"), 1)
        self.assertTrue(os.path.exists(self.pak))              # patched game: the last applied mods stay

    def test_an_unpatched_game_loses_the_mod_pak(self):
        self.patch_exe(exepatch.ORIG)
        self.settings(os.path.join(self.dir, "gone.exe"))
        self.assertEqual(self.play(), 7)
        self.assertFalse(os.path.exists(self.pak))

    def test_missing_or_broken_settings_still_start_the_game(self):
        self.assertEqual(self.play(), 7)
        open(os.path.join(self.dir, "launcher.json"), "w").write("{nonsense")
        self.assertEqual(self.play(), 7)
        self.assertTrue(os.path.exists(self.pak))

    def test_adds_the_switches_the_manager_listed_while_applying(self):
        import subprocess
        out = os.path.join(self.dir, "args.txt")
        fake_game = os.path.join(self.dir, "game.cmd")
        open(fake_game, "w").write('@echo %%*> "%s"\n' % out)
        later = os.path.join(self.dir, "later.json")
        manager = os.path.join(self.dir, "manager.cmd")
        # the manager rewrites launcher.json while it runs: the new switches count for this very launch
        open(manager, "w").write('@copy /y "%s" "%s" >nul\n' % (later, os.path.join(self.dir, "launcher.json")))
        self.settings(manager)
        data = json.load(open(os.path.join(self.dir, "launcher.json")))
        json.dump(dict(data, args=["-NoStartupMovie", "-windowed"]), open(later, "w"))
        subprocess.run([self.exe_copy, "cmd", "/c", fake_game, "-nostartupmovie"], env=self.env, timeout=60, check=True)
        self.assertEqual(open(out).read().split(), ["-nostartupmovie", "-windowed"])

    def test_install_notice_when_it_vanishes_and_remove(self):
        from unittest import mock
        target = os.path.join(tempfile.mkdtemp(), "L")
        cfg_before = self.paths.load_config()
        try:
            with mock.patch.dict(os.environ, {"SGMM_LAUNCHER_DIR": target}), \
                    mock.patch.object(self.launcher, "bundled", return_value=self.exe), \
                    mock.patch.object(self.launcher, "available", return_value=True):
                self.paths.save_config(dict(cfg_before, game_dir=self.game, launcher_installed=False))
                self.assertEqual(self.launcher.status(), "none")
                line = cli.prepare_launch_option()
                self.assertEqual(line, '"%s" %%command%%' % self.launcher.exe())
                self.assertEqual(self.launcher.status(), "ok")
                os.remove(self.launcher.exe())                   # as a quarantine would
                self.launcher.refresh()
                self.assertEqual(self.launcher.status(), "missing")
                self.launcher.install()
                self.assertEqual(self.launcher.status(), "ok")
                self.launcher.remove()
                self.assertEqual(self.launcher.status(), "none")
                self.assertFalse(os.path.exists(target))
        finally:
            self.paths.save_config(cfg_before)


class Browsing(unittest.TestCase):
    STATE = {"installed": {"zeta": {"name": "Zeta Sounds", "dir": "nowhere"}, "local": {"name": "My Local", "dir": "nowhere"}},
             "priority": {}}
    REMOTE = {"zeta": {"name": "Zeta Sounds", "description": "boom", "downloads": 5, "updated": "2026-01-01"},
              "alpha": {"name": "Alpha Music", "description": "tunes", "downloads": 50, "updated": "2026-03-01"},
              "beta": {"name": "beta voices", "description": "talk", "updated": "2026-02-01"}}

    def ids(self, **kw):
        from sgmm import browse
        return browse.listing(self.STATE, self.REMOTE, **kw)

    def test_views(self):
        self.assertEqual(sorted(self.ids(view="all")), ["alpha", "beta", "local", "zeta"])
        self.assertEqual(sorted(self.ids(view="store")), ["alpha", "beta", "zeta"])
        self.assertEqual(sorted(self.ids(view="installed")), ["local", "zeta"])

    def test_sorting_and_direction(self):
        self.assertEqual(self.ids(), ["alpha", "zeta", "beta", "local"])             # popular; ties A-Z
        self.assertEqual(self.ids(reverse=True), ["beta", "local", "zeta", "alpha"])
        self.assertEqual(self.ids(sort="alphabetical"), ["alpha", "beta", "local", "zeta"])
        self.assertEqual(self.ids(sort="alphabetical", reverse=True), ["zeta", "local", "beta", "alpha"])
        self.assertEqual(self.ids(sort="newest"), ["alpha", "beta", "zeta", "local"])
        self.assertEqual(self.ids(sort="newest", reverse=True), ["local", "zeta", "beta", "alpha"])

    def test_search_covers_name_and_description_and_needs_every_word(self):
        self.assertEqual(self.ids(query="MUSIC"), ["alpha"])
        self.assertEqual(self.ids(query="boom zeta"), ["zeta"])
        self.assertEqual(self.ids(query="boom alpha"), [])
        self.assertEqual(self.ids(query="voices", view="installed"), [])

    def test_category_filters(self):
        from sgmm import browse
        remote = {"c": {"name": "c", "side": "client", "tags": ["sounds"]},
                  "b": {"name": "b", "side": "both", "tags": ["gameplay", "skins"]},
                  "s": {"name": "s", "side": "server", "tags": ["ui", "nonsense"]}, "plain": {"name": "plain"}}
        s = {"installed": {}, "priority": {}}

        def ids(**kw):
            return browse.listing(s, remote, sort="alphabetical", **kw)
        self.assertEqual(ids(), ["b", "c", "plain", "s"])
        self.assertEqual(ids(sides={"client", "server"}), ["c", "plain", "s"])
        self.assertEqual(ids(tags={"skins"}), ["b", "plain"])                      # any one of its tags is enough
        self.assertEqual(ids(sides=set()), ["plain"])                              # undeclared mods stay visible
        self.assertEqual(ids(sides={"both"}, tags={"sounds"}), ["plain"])          # both columns must allow it
        self.assertEqual(browse.categories_of(s, remote, "s"), ("server", ["ui"]))

    def test_priority_sort_puts_the_winning_mod_first(self):
        from sgmm import browse
        s = {"installed": {"a": {"name": "a"}, "b": {"name": "b"}, "c": {"name": "c"}},
             "priority": {"a": 2, "b": 3, "c": 1}}
        self.assertEqual(browse.listing(s, {}, "installed", sort="priority"), ["b", "a", "c"])
        self.assertEqual(browse.listing(s, {}, "installed", sort="priority", reverse=True), ["c", "a", "b"])

    def test_fuzzy_search(self):
        from sgmm import fuzzy
        def hit(query, name, text=""):
            return fuzzy.matches(query, (name,), (text,))
        for query, name in (("REPO", "R.E.P.O"), ("r.e.p.o", "REPO"), ("fiev", "Five Nights"), ("overhual", "Music Overhaul"),
                            ("musicoverhaul", "Music Overhaul"), ("anounc", "Announcer Pack"), ("pokemon", "Pok\u00e9mon"),
                            ("halo infinte", "Halo Infinite Kills"), ("mus", "Music Overhaul"), ("", "Anything")):
            self.assertTrue(hit(query, name), (query, name))
        for query, name in (("xyz", "Music Overhaul"), ("sfx", "Music Overhaul"), ("halo music", "Halo Kills"),
                            ("2024", "Pack 2025"), ("cat", "Car Sounds"), ("weapons", "Music Overhaul")):
            self.assertFalse(hit(query, name), (query, name))
        self.assertTrue(hit("lobby trakc", "X", "Custom Game lobby track, time-left tracks"))
        self.assertTrue(hit("left", "X", "time-left tracks"))

    def test_the_window_controls_filter_the_cards(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui, paths
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        json.dump({"schema": 1, "mods": [{"id": i, "name": i, "version": "1", "description": "",
                                          "package": {"url": "x.zip"}} for i in ("one", "two")]}, open(cat, "w"))
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        s = state.load()
        s.update(installed={}, enabled=[], priority={})
        state.save(s)
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()
            end = time.time() + 10
            while len(a.remote) < 2 and time.time() < end:
                a.update()
                time.sleep(0.02)

            def cards():
                a.update()
                return len([w for w in a.inner.winfo_children() if isinstance(w, tkinter.Canvas)])
            a.refresh()
            bar = a.filters
            self.assertEqual((bar.tab, bar.sort, bar.reverse), ("installed", "priority", False))
            self.assertEqual(cards(), 0)
            a.show_tab("store")
            self.assertEqual(cards(), 2)
            self.assertEqual((bar.sort, bar.reverse), ("popular", False))
            cap = a.winfo_screenwidth() // 5
            usual = a.geometry()
            for size in ("%dx%d" % (a.winfo_screenwidth(), a.art.px(760)), usual):
                a.geometry(size)
                for _ in range(20):
                    a.update()
                    time.sleep(0.01)
                self.assertLessEqual(bar.search.winfo_width(), cap + 4)            # never a sprawling search box
                self.assertLessEqual(bar.arrow.winfo_x() + bar.arrow.winfo_width(), bar.winfo_width() + 1)   # all fits
            bar.search.var.set("two")
            end = time.time() + 5
            while bar.query != "two" and time.time() < end:
                a.update()
                time.sleep(0.02)
            self.assertEqual(cards(), 1)
            bar.search.entry.focus_force()
            a.update()
            self.assertTrue(bar.search.focused)
            bar.search.entry.event_generate("<Button-1>", x=2, y=2)     # clicking the box itself keeps it
            a.update()
            self.assertTrue(bar.search.focused)
            a.list.event_generate("<Button-1>", x=5, y=5)               # clicking elsewhere leaves it
            a.update()
            self.assertFalse(bar.search.focused)
            bar.search.var.set("")
            bar.set_query("")
            bar.toggle_menu(bar.sort_box)
            self.assertIsNotNone(bar.menu)
            bar.sort_box.choose("newest")
            self.assertIsNone(bar.menu)
            bar.flip()
            self.assertEqual((bar.sort, bar.reverse), ("newest", True))
            bar.sort_box.choose("alphabetical")
            self.assertFalse(bar.reverse)
            a.show_tab("installed")                                      # each tab keeps its own sort
            self.assertEqual((bar.sort, bar.reverse), ("priority", False))
            self.assertEqual(bar.sort_box.itemcget(bar.sort_box.txt, "text"), "Priority")
            a.show_tab("store")
            self.assertEqual(bar.sort, "alphabetical")
            self.assertEqual(bar.allowed(), {"sides": None, "tags": None})
            bar.toggle_filters()
            a.update()
            self.assertEqual(len(bar.checks), 7)
            self.assertTrue(all(c.on for c in bar.checks.values()))
            bar.checks["sounds"].event_generate("<Button-1>", x=5, y=5)      # ticking keeps the list open
            a.update()
            self.assertIsNotNone(bar.menu)
            self.assertTrue(bar.filtering())
            self.assertNotIn("sounds", bar.allowed()["tags"])
            bar.reset_filters()
            self.assertFalse(bar.filtering())
            pop, button = bar.menu, bar.filter_button
            # the panel grows out of the button: its tab covers it, and the panel hangs below
            self.assertLessEqual(pop.winfo_rootx() + pop.tab[0], button.winfo_rootx())
            self.assertGreaterEqual(pop.winfo_rootx() + pop.tab[2], button.winfo_rootx() + button.winfo_width())
            self.assertGreater(pop.winfo_rooty() + pop.origin[1], button.winfo_rooty() + button.winfo_height())
            self.assertEqual(pop.alpha.getpixel((0, 0)), 0)                      # rounded: the corners are cut away
            self.assertEqual(pop.alpha.getpixel((0, pop.size[1] - 1)), 0)
            x, y = (pop.tab[0] + pop.tab[2]) // 2, (pop.tab[1] + pop.tab[3]) // 2
            self.assertEqual(pop.alpha.getpixel((x, y)), 255)
            pop.event_generate("<Button-1>", x=x, y=y)                           # clicking the tab closes it
            a.update()
            self.assertIsNone(bar.menu)
        finally:
            a.destroy()
            paths.save_config(before)


class TitleBarWindow(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows only: on Linux the desktop draws the title bar")
    def test_the_custom_title_bar_keeps_the_window_working(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import ctypes
        from unittest import mock
        from sgmm import gui, paths, titlebar
        before = paths.load_config()
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        json.dump({"schema": 1, "mods": []}, open(cat, "w"))
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        a = gui.App()
        try:
            def settle():
                import time
                for _ in range(25):
                    a.update()
                    time.sleep(0.01)

            def style():
                return ctypes.windll.user32.GetWindowLongW(titlebar._hwnd(a), titlebar.GWL_STYLE)
            settle()
            bar = a.title_bar
            self.assertIsNotNone(bar)

            def check():
                from ctypes import wintypes
                outer = wintypes.RECT()
                ctypes.windll.user32.GetWindowRect(titlebar._hwnd(a), ctypes.byref(outer))
                self.assertEqual(bar.winfo_rooty(), outer.top)                        # flush with the top edge
                self.assertNotEqual(style() & titlebar.WS_CAPTION, titlebar.WS_CAPTION)
                self.assertTrue(style() & titlebar.WS_THICKFRAME)
            check()
            size = (a.winfo_width(), a.winfo_height())
            bar.toggle_zoom()
            settle()
            self.assertEqual(a.state(), "zoomed")
            self.assertEqual(a.banner.photo.width(), a.head.winfo_width())           # the art fills a wide window
            area = titlebar._work_area(titlebar._hwnd(a))
            from ctypes import wintypes
            whole = wintypes.RECT()                                   # the window itself, not just its contents
            ctypes.windll.user32.GetWindowRect(titlebar._hwnd(a), ctypes.byref(whole))
            self.assertLessEqual(whole.bottom, area.bottom)           # nothing laid over the taskbar
            self.assertEqual((bar.winfo_rootx(), bar.winfo_rooty()), (area.left, area.top))   # nothing cut off
            self.assertEqual(a.winfo_rooty() + a.winfo_height(), area.bottom)           # the taskbar stays visible
            bar.toggle_zoom()
            settle()
            self.assertEqual(a.state(), "normal")
            self.assertEqual((a.winfo_width(), a.winfo_height()), size)                  # back to the same size
            self.assertEqual(a.banner.photo.width(), a.head.winfo_width())
            a.iconify()
            settle()
            a.deiconify()
            settle()
            check()
            width = bar.winfo_width()
            self.assertEqual(bar._edge_at(width // 2, 1), titlebar.HTTOP)             # the top edge still resizes
            self.assertEqual(bar._edge_at(1, 1), titlebar.HTTOPLEFT)
            self.assertIsNone(bar._edge_at(width - 5, 0))                             # but never over the buttons
            self.assertEqual([bar._button_at(width - bar.px(n), 5) for n in (10, 60, 110, 200)],
                             ["close", "zoom", "minimise", None])
            with mock.patch.object(a, "on_close") as close:
                event = mock.Mock(x=width - 10, y=10, x_root=0, y_root=0)
                bar._down(event)
                bar._up(event)
                close.assert_called_once()
        finally:
            a.destroy()
            paths.save_config(before)


class Layout(unittest.TestCase):
    def test_narrow_cards_expand_one_at_a_time_and_wide_windows_get_a_panel(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from unittest import mock
        from sgmm import details, gui, paths
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        json.dump({"schema": 1, "mods": [{"id": i, "name": i, "version": "1", "description": "d " * 150,
                                          "details": "More.", "downloads": 3, "updated": "2026-02-03",
                                          "side": "both", "tags": ["sounds", "ui"],
                                          "package": {"url": "x.zip", "size": 5000000}} for i in ("one", "two")]},
                  open(cat, "w"))
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        s = state.load()
        s.update(installed={}, enabled=[], priority={})
        state.save(s)
        facts = dict(details.info(s, {"one": json.load(open(cat))["mods"][0]}, "one")["facts"])
        self.assertEqual((facts["Latest"], facts["Size"], facts["Updated"]), ("v1", "5.0 MB", "2026-02-03"))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def settle(seconds=0.4):
                end = time.time() + seconds
                while time.time() < end:
                    a.update()
                    time.sleep(0.01)
            end = time.time() + 10
            while len(a.remote) < 2 and time.time() < end:
                a.update()
                time.sleep(0.02)
            a.show_tab("store")
            a.geometry("%dx%d" % (a.art.px(900), a.art.px(700)))
            settle()
            self.assertFalse(a.wide)
            self.assertFalse(a.panel.winfo_ismapped())
            with mock.patch.object(a, "refresh_catalog") as reload:        # the icon still refreshes
                a.refresh_button.event_generate("<Enter>")
                a.update()
                self.assertEqual(a.refresh_button.tip.cget("text"), "Refresh catalog")
                a.refresh_button.event_generate("<ButtonRelease-1>", x=5, y=5)
                a.update()
                a.refresh_button.event_generate("<Leave>")
                reload.assert_called_once_with()
            search, last = a.filters.search, a.tool_buttons[-1]            # at the smallest size nothing is cut off
            self.assertGreaterEqual(search.winfo_width(), a.art.px(90))
            self.assertEqual(search.winfo_width(), int(search.cget("width")))
            self.assertLessEqual(last.winfo_rootx() + last.winfo_width(), a.body.winfo_rootx() + a.body.winfo_width())
            small = int(a.cards["one"].cget("height"))

            def chips():
                card = a.cards["one"]                                  # readable on the closed card
                return [card.itemcget(i, "text") for i in card.find_withtag("chip") if card.type(i) == "text"]
            self.assertEqual(chips(), ["Client-Server", "Sounds", "UI/UX"])
            card, st = a.cards["one"], state.load()
            card.delete("chip")
            a._category_chips(card, st, "one", 0, a.art.px(170))       # too narrow: the rest is counted
            self.assertEqual(chips()[0], "Client-Server")
            self.assertTrue(chips()[-1].startswith("+"), chips())
            a.paint_card(st, "one")
            a.select("one")
            settle()
            self.assertGreater(int(a.cards["one"].cget("height")), small)
            a.select("two")                                            # only one is ever open
            settle()
            self.assertEqual(int(a.cards["one"].cget("height")), small)
            self.assertGreater(int(a.cards["two"].cget("height")), small)
            a.select("two")
            self.assertEqual(int(a.cards["two"].cget("height")), small)

            column = max(a.winfo_screenwidth() // 3, a.art.px(848))
            if a.winfo_screenwidth() - column < a.art.px(420):
                self.skipTest("screen too narrow for the side panel")
            def zoom(on):
                if a.title_bar is not None:
                    a.title_bar.toggle_zoom()
                else:                                                  # Linux: the desktop's own title bar
                    a.attributes("-zoomed", on)
            zoom(True)
            settle(0.8)
            self.assertTrue(a.wide)
            self.assertTrue(a.panel.winfo_ismapped())
            self.assertLessEqual(a.left.winfo_width(), column + 2)
            last = a.tool_buttons[-1]                                  # the toolbar stays together, on the left
            self.assertLessEqual(last.winfo_rootx() + last.winfo_width(), a.left.winfo_rootx() + column + 2)
            idle = len(a.panel.find_all())
            a.select("one")
            settle()
            self.assertGreater(len(a.panel.find_all()), idle)           # details replace the idle art
            self.assertEqual(int(a.cards["one"].cget("height")), small)  # no drop-down while the panel shows
            a.select("one")
            self.assertEqual(len(a.panel.find_all()), idle)
            zoom(False)                                                  # and back: the list takes the width again
            settle(0.8)
            self.assertFalse(a.wide)
            self.assertEqual(a.left.winfo_width(), a.body.winfo_width())
            self.assertEqual(a.card_width, a.list.winfo_width())
            last = a.tool_buttons[-1]
            self.assertLessEqual(last.winfo_rootx() + last.winfo_width(), a.body.winfo_rootx() + a.body.winfo_width())
        finally:
            a.destroy()
            paths.save_config(before)


class CardIcons(unittest.TestCase):
    def test_remove_and_options_are_icons_that_brighten_and_work(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from unittest import mock
        from sgmm import gui, icons, paths
        self.assertLess(max(icons.picture("remove", 1.0, icons.IDLE).getchannel("A").getdata()),
                        max(icons.picture("remove", 1.0, icons.HOVER).getchannel("A").getdata()))
        d = tempfile.mkdtemp()
        json.dump({"schema": 1, "id": "ic", "name": "Icons", "version": "1", "ops": [],
                   "options": {"n": {"type": "int", "default": 1}}}, open(os.path.join(d, "mod.json"), "w"))
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        catalog.install_folder(d, s)
        state.save(s)
        cat = os.path.join(d, "catalog.json")
        json.dump({"schema": 1, "mods": []}, open(cat, "w"))
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def settle():
                for _ in range(40):
                    a.update()
                    time.sleep(0.01)
            settle()
            for kind, name, handler in (("remove", "Remove", "on_remove"), ("options", "Options", "on_options")):
                card = a.cards["ic"]
                x1, y1, x2, y2 = card.bbox("icon-" + kind)
                point = {"x": (x1 + x2) // 2, "y": (y1 + y2) // 2}
                with mock.patch.object(a, handler) as called:
                    card.event_generate("<Motion>", **point)
                    a.update()
                    self.assertEqual(a.tip.cget("text"), name)
                    card.event_generate("<Button-1>", **point)
                    card.event_generate("<ButtonRelease-1>", **point)
                    a.update()
                    called.assert_called_once_with("ic")
                self.assertIsNone(a.selected)                       # an icon click doesn't open the card
                card.event_generate("<Motion>", x=2, y=2)
                a.update()
                self.assertIsNone(a.tip)
        finally:
            a.destroy()
            paths.save_config(before)


class Volume(unittest.TestCase):
    @staticmethod
    def node(obj_id, parent=0, props=()):
        body = struct.pack("<IBBBBIIB", obj_id, 6, 0, 0, 0, 99, parent, 0)
        body += bytes([len(props)]) + bytes(p for p, _ in props) + b"".join(struct.pack("<f", v) for _, v in props)
        body += b"TAIL"
        return bytes([13]) + struct.pack("<I", len(body)) + body

    @staticmethod
    def volumes(data):
        out = {}
        for t, i, r in hirc.hirc_objects(dict(hirc.chunks(data))[b"HIRC"]):
            n = r[22]
            ids = list(r[23:23 + n])
            out[i] = struct.unpack_from("<f", r, 23 + n + 4 * ids.index(0))[0] if 0 in ids else None
            assert r.endswith(b"TAIL")
        return out

    def test_roots_get_louder_or_quieter_and_children_are_left_alone(self):
        data = bank([self.node(1, 0, [(0, -5.0), (7, 3.0)]), self.node(2, 0, [(7, 3.0)]), self.node(3, 1, [(0, -2.0)])])
        new = hirc.adjust_volume(data, -6.0)
        got = self.volumes(new)
        self.assertAlmostEqual(got[1], -11.0)
        self.assertAlmostEqual(got[2], -6.0)                          # property added where it was missing
        self.assertAlmostEqual(got[3], -2.0)
        self.assertEqual(hirc.adjust_volume(data, 0), data)          # 1.0x changes nothing at all

    def test_float_options_and_the_ranges(self):
        spec = {"type": "float", "min": 0.0, "max": 2.0}
        self.assertEqual(cli.parse_value(spec, "0.5"), 0.5)
        for bad in ("2.5", "-1", "nan", "loud"):
            with self.assertRaises(ValueError):
                cli.parse_value(spec, bad)

    def test_the_options_panel_saves_only_changes(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui, options_dialog, paths
        d = tempfile.mkdtemp()
        vol = {"type": "float", "default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "unit": "x", "label": "Vol",
               "help": "How loud."}
        json.dump({"schema": 1, "id": "vo", "name": "Volumes", "version": "1", "ops": [], "options": {
            "a": vol, "b": {"type": "bool", "default": False}, "c": {"type": "choice", "default": "x", "choices": ["x", "y"]},
            "t": {"type": "string", "default": "hi"}}}, open(os.path.join(d, "mod.json"), "w"))
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        catalog.install_folder(d, s)
        state.save(s)
        cat = os.path.join(d, "catalog.json")
        json.dump({"schema": 1, "mods": []}, open(cat, "w"))
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[], auto_apply=False))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def settle():
                for _ in range(30):
                    a.update()
                    time.sleep(0.01)
            settle()
            a.on_options("vo")
            settle()
            dialog = a.modal
            box = dialog.box
            self.assertTrue(box.winfo_ismapped())
            centre = box.winfo_rootx() + box.winfo_width() // 2
            self.assertAlmostEqual(centre, a.winfo_rootx() + a.winfo_width() // 2, delta=3)
            x1, y1, x2, y2 = box.bbox("opt-a-hit")
            box.event_generate("<ButtonPress-1>", x=x2 - 4, y=(y1 + y2) // 2)  # click the far end
            box.event_generate("<ButtonRelease-1>", x=x2 - 4, y=(y1 + y2) // 2)
            a.update()
            self.assertEqual(dialog.values["a"], 2.0)
            self.assertEqual(options_dialog.show(vol, 2.0), "2.00x")
            dialog.save()
            a.update()
            self.assertIsNone(a.modal)
            self.assertEqual(state.load()["options"]["vo"], {"a": 2.0})
            a.on_options("vo")
            settle()
            a.modal.reset()
            self.assertEqual(a.modal.values["a"], 1.0)
            a.event_generate("<Escape>")                                      # cancel: nothing written
            a.update()
            if a.modal:
                a.modal.close()
            self.assertEqual(state.load()["options"]["vo"], {"a": 2.0})
        finally:
            a.destroy()
            paths.save_config(before)


class Readability(unittest.TestCase):
    def test_dots_are_half_as_strong_around_content_and_untouched_elsewhere(self):
        from sgmm import setup_screen as ss
        px = lambda v: max(1, int(round(v)))
        base = ss.dot_matrix(px, 440, 220)
        calm = ss.dot_matrix(px, 440, 220, [(40, 40, 200, 80)])

        def glow(im, box):                       # how far the brightest dot stands out from the fill
            return max(im.crop(box).getdata(), key=sum)[2] - ss.rgb(ss.PANEL_FILL)[2]
        for box in ((44, 44, 196, 76), (30, 40, 40, 80)):                    # under, and just beside
            self.assertAlmostEqual(glow(calm, box) / float(glow(base, box)), ss.CALM, delta=0.08)
        self.assertEqual(calm.crop((300, 140, 440, 220)).tobytes(), base.crop((300, 140, 440, 220)).tobytes())


class Dependencies(unittest.TestCase):
    def fresh(self, **installed):
        """installed: id -> (version, dependencies, enabled)"""
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={}, deployed={})
        for mid, (version, needs, on) in installed.items():
            d = tempfile.mkdtemp()
            json.dump({"schema": 1, "id": mid, "name": mid, "version": version, "dependencies": needs, "ops": []},
                      open(os.path.join(d, "mod.json"), "w"))
            s["installed"][mid] = {"version": version, "dir": d, "name": mid}
            if on:
                s["enabled"].append(mid)
        state.save(s)
        return s

    def test_plans_install_order_versions_loops_and_whats_missing(self):
        from sgmm import deps
        s = self.fresh(old=("1.0.0", [], True), off=("2.0.0", [], False))
        remote = {"net": {"version": "1.0.0", "dependencies": ["core", "off"]},
                  "core": {"version": "1.0.0", "dependencies": ["net"]},          # a loop
                  "old": {"version": "1.5.0"}}
        root = {"dependencies": ["net", {"id": "old", "version": "1.2.0"}, "ghost", {"id": "core", "version": "9"}]}
        p = deps.plan(s, remote, {"game": root})
        self.assertIn("net", p.install)
        self.assertIn("old", p.install)                                  # installed, but too old
        self.assertEqual(p.enable, ["off"])
        self.assertEqual(sorted(m for m, _why in p.missing), ["core", "ghost"])
        simple = deps.plan(s, {"net": {"version": "1", "dependencies": ["core"]}, "core": {"version": "1"}},
                           {"game": {"dependencies": ["net"]}})
        self.assertEqual(simple.install, ["core", "net"])                 # what is needed comes first

    def test_dependents_unmet_and_apply_refuses_a_broken_set(self):
        from sgmm import deps
        s = self.fresh(lib=("1.0.0", [], True), mid=("1", ["lib"], True), top=("1", ["mid"], True),
                       picky=("1", [{"id": "lib", "version": "2.0"}], False))
        self.assertEqual(sorted(deps.dependents(s, "lib")), ["mid", "top"])
        self.assertEqual(deps.unmet(s, "picky"), [("lib", "needs version 2.0 or newer")])
        compose.check_mods(s)
        s["enabled"].remove("lib")
        self.assertEqual(deps.unmet(s, "mid"), [("lib", "switched off")])
        with self.assertRaises(compose.ComposeError):
            compose.check_mods(s)

    def test_the_install_popup_and_the_switch_off_question(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import deps, details, gui, paths
        d = tempfile.mkdtemp()
        mods = []
        for mid, needs, size in (("app", ["lib"], 3000000), ("lib", ["base"], 2000000), ("base", [], 500000)):
            zp = os.path.join(d, mid + ".zip")
            man = {"schema": 1, "id": mid, "name": mid.title(), "version": "1.0", "dependencies": needs, "ops": []}
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("mod.json", json.dumps(man))
            mods.append({"id": mid, "name": mid.title(), "version": "1.0", "description": "", "dependencies": needs,
                         "installed_size": size, "package": {"url": mid + ".zip", "sha256": catalog.sha256_file(zp)}})
        cat = os.path.join(d, "catalog.json")
        json.dump({"schema": 1, "mods": mods}, open(cat, "w"))
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[], auto_apply=False))
        self.fresh()
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def until(condition):
                end = time.time() + 20
                while time.time() < end:
                    a.update()
                    if condition():
                        return
                    time.sleep(0.02)
                self.fail("timed out")

            def click(tag):
                box = a.modal.box
                x1, y1, x2, y2 = box.bbox(tag)
                point = {"x": (x1 + x2) // 2, "y": (y1 + y2) // 2}
                for event in ("<Motion>", "<Button-1>", "<ButtonRelease-1>"):
                    box.event_generate(event, **point)
                a.update()
            until(lambda: len(a.remote) == 3)
            a.install("app")
            dialog = a.modal
            self.assertEqual([r["id"] for r in dialog.rows], ["base", "lib"])
            self.assertEqual((dialog.subject["id"], dialog.subject["name"], dialog.subject["size"]),
                             ("app", "App", 3000000))                       # its own card, above the question
            texts = [dialog.box.itemcget(i, "text") for i in dialog.box.find_all() if dialog.box.type(i) == "text"]
            self.assertIn("Total size: 5.5 MB", texts)                       # the libraries and the mod itself
            self.assertIn("This mod has required dependencies to function. Would you like to install all?", texts)
            self.assertIn("0.5 MB", texts)
            x_total, x_button = dialog.box.bbox("total")[2], dialog.box.bbox("yes")[0]
            self.assertLess(x_total, x_button)                              # the total sits left of Install All
            click("cancel")
            self.assertIsNone(a.modal)
            self.assertEqual(state.load()["installed"], {})                 # cancelled: nothing at all
            a.install("app")
            click("yes")
            until(lambda: not a.busy and len(state.load()["installed"]) == 3)
            self.assertEqual(sorted(state.load()["enabled"]), ["app", "base", "lib"])
            until(lambda: not a.busy)
            a.toggle("base", False)                                         # others need it: ask first
            self.assertIsNotNone(a.modal)
            self.assertIn("base", state.load()["enabled"])
            dialog = a.modal                                                # the same list as removing, without sizes added up
            self.assertEqual(sorted(r["id"] for r in dialog.rows), ["app", "lib"])
            texts = [dialog.box.itemcget(i, "text") for i in dialog.box.find_all() if dialog.box.type(i) == "text"]
            self.assertIn("This mod is a dependency. Do you want to disable all these mods?", texts)
            self.assertIn("Disable All", texts)
            self.assertEqual(dialog.subject["id"], "base")                  # its own card, above the question
            self.assertLess(dialog.box.bbox("subject")[3], dialog.box.bbox("row")[1])
            self.assertFalse(dialog.box.find_withtag("total"))
            click("yes")
            until(lambda: not a.busy and not state.load()["enabled"])
            until(lambda: not a.busy)
            a.toggle("app", True)                                           # brings its libraries back, no popup
            self.assertIsNone(a.modal)
            until(lambda: not a.busy and len(state.load()["enabled"]) == 3)
            until(lambda: not a.busy)
            a.toggle("app", False)                                          # nothing needs it: no question
            self.assertIsNone(a.modal)
            until(lambda: not a.busy and "app" not in state.load()["enabled"])
            until(lambda: not a.busy)
            a.on_remove("base")                       # a dependency (of a switched-off mod too): list them all
            dialog = a.modal
            self.assertEqual(sorted(r["id"] for r in dialog.rows), ["app", "lib"])
            texts = [dialog.box.itemcget(i, "text") for i in dialog.box.find_all() if dialog.box.type(i) == "text"]
            self.assertIn("This mod is a dependency. Do you want to remove all these mods?", texts)
            self.assertIn("Remove All", texts)
            own = sum(deps.installed_size(state.load(), m) for m in ("app", "lib", "base"))
            self.assertIn("Total size: %s" % details.format_size(own), texts)
            click("cancel")
            self.assertEqual(len(state.load()["installed"]), 3)
            a.on_remove("base")
            click("yes")
            until(lambda: not a.busy and not state.load()["installed"])
        finally:
            a.destroy()
            paths.save_config(before)


class SavingState(unittest.TestCase):
    def test_saving_waits_out_a_reader(self):
        import threading
        s = state.load()
        state.save(s)
        held = open(state._file(), encoding="utf-8")          # on Windows this blocks replacing the file
        threading.Timer(0.15, held.close).start()
        s["rotation"] = {"x": 1}
        state.save(s)
        self.assertEqual(state.load()["rotation"], {"x": 1})


class Tabs(unittest.TestCase):
    def test_the_count_sits_in_the_middle_of_its_pill(self):
        from sgmm import tabs
        for scale in (1.0, 1.25, 1.5, 2.0):
            for text in ("0", "1", "8", "12", "147"):
                im = tabs.count_badge(scale, text, True).convert("RGB")
                w, h = im.size
                ink = [(x, y) for y in range(h) for x in range(w) if im.getpixel((x, y))[0] > 170]  # white digits
                xs, ys = [x for x, _ in ink], [y for _, y in ink]
                self.assertLessEqual(abs(min(ys) - (h - 1 - max(ys))), 1, (scale, text, min(ys), max(ys), h))
                self.assertLessEqual(abs(min(xs) - (w - 1 - max(xs))), 2, (scale, text))

    def test_empty_installed_leads_to_the_store_which_only_installs(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui, paths
        d = tempfile.mkdtemp()
        zp = os.path.join(d, "tab.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("mod.json", json.dumps({"schema": 1, "id": "tab", "name": "Tab Mod", "version": "1.0", "ops": []}))
        cat = os.path.join(d, "catalog.json")
        good = {"schema": 1, "mods": [{"id": "tab", "name": "Tab Mod", "version": "1.0", "description": "",
                                       "package": {"url": "tab.zip", "sha256": catalog.sha256_file(zp)}}]}
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=os.path.join(d, "missing.json"), game_dir=tempfile.mkdtemp(),
                               extra_catalogs=[], auto_apply=False))
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        state.save(s)
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def until(condition):
                end = time.time() + 20
                while time.time() < end:
                    a.update()
                    if condition():
                        return
                    time.sleep(0.02)
                self.fail("timed out")

            def label(button):
                return button.itemcget(button.txt, "text")

            def shown():
                return [w for w in (a.file_button, a.refresh_button, a.catalog_button) if w.winfo_ismapped()]
            until(lambda: a.catalog_state == "failed" and a.empty_button is not None)
            self.assertEqual(a.filters.tab, "installed")                 # opens here even with nothing installed
            self.assertEqual(label(a.empty_button), "Go to Store")
            a.update()
            self.assertEqual(shown(), [a.file_button])
            a.empty_button.cmd()
            a.update()
            self.assertEqual(a.filters.tab, "store")
            self.assertEqual(shown(), [a.refresh_button, a.catalog_button])
            self.assertEqual(label(a.empty_button), "Try again")         # the catalog could not be reached
            json.dump(good, open(cat, "w"))
            paths.save_config(dict(paths.load_config(), catalog_url=cat))
            a.empty_button.cmd()
            until(lambda: "tab" in a.cards)
            self.assertEqual(a.tabs.counts, {"installed": 0, "store": 1})
            a.install("tab")
            until(lambda: not a.busy and "tab" in state.load()["installed"])
            until(lambda: a.cards and a.cards["tab"].find_withtag("installed-mark"))
            self.assertEqual(a.filters.tab, "store")                     # installing never jumps tabs
            card = a.cards["tab"]
            self.assertFalse(card.find_withtag("control"))              # no switch, gear or trash in the Store
            self.assertFalse(card.winfo_children())
            a.tabs.event_generate("<ButtonRelease-1>", x=a.tabs.spans["installed"][0] + 5, y=10)
            a.update()
            self.assertEqual(a.filters.tab, "installed")
            self.assertTrue(a.cards["tab"].find_withtag("control"))
            self.assertEqual(a.tabs.counts["installed"], 1)
            a.filters.set_query("zzz")                                    # no match anywhere: nothing to offer
            a.update()
            self.assertIsNone(a.empty_button)
            a.filters.set_query("")
            a.remote["other"] = {"id": "other", "name": "Other Thing", "version": "1", "package": {"url": "x.zip"}}
            a.filters.set_query("other")
            a.update()
            self.assertIn("1 result in Store", label(a.empty_button))
            a.empty_button.cmd()
            a.update()
            self.assertEqual((a.filters.tab, list(a.cards)), ("store", ["other"]))
            a.filters.set_query("")
            self.assertFalse(a.tabs.find_withtag("update-dot"))
            a.remote["tab"]["version"] = "2.0"
            a.refresh()
            a.update()
            self.assertTrue(a.tabs.find_withtag("update-dot"))            # seen from the Store
            self.assertFalse(hasattr(a, "bar") and a.bar.winfo_exists())
            a.show_tab("installed")
            a.update()
            self.assertTrue(a.bar.winfo_exists())
        finally:
            a.destroy()
            paths.save_config(before)


class History(unittest.TestCase):
    def setUp(self):
        from sgmm import history
        self.h = history
        if os.path.exists(history.file()):
            os.remove(history.file())
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={})

    def package(self, version):
        zp = os.path.join(tempfile.mkdtemp(), "h.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("mod.json", json.dumps({"schema": 1, "id": "hm", "name": "H Mod", "version": version}))
        return zp

    def test_installs_updates_downgrades_and_removal_are_recorded(self):
        for v in ("1.0.0", "1.1.0", "1.1.0", "1.0.0"):
            catalog.install_package(self.package(v), self.s)
        catalog.remove("hm", self.s)
        self.assertEqual([e["action"] for e in self.h.entries("hm")],
                         ["installed", "updated", "reinstalled", "downgraded", "removed"])
        self.assertEqual(self.h.describe(self.h.entries()[1]), "Updated v1.0.0 \u2192 v1.1.0")
        self.assertEqual(self.h.previous_version("hm", None)[0], "1.0.0")
        self.assertTrue(self.h.lines("hm")[0].endswith("Removed v1.0.0"))                  # newest first

    def test_details_show_the_version_to_go_back_to(self):
        from sgmm import details
        catalog.install_package(self.package("1.0.0"), self.s)
        self.assertNotIn("Previous", dict(details.info(self.s, {}, "hm")["facts"]))
        catalog.install_package(self.package("2.0.0"), self.s)
        facts = dict(details.info(self.s, {}, "hm")["facts"])
        self.assertTrue(facts["Previous"].startswith("v1.0.0 (replaced "))
        self.assertIn("Updated v1.0.0 \u2192 v2.0.0", facts["History"])

    def test_a_failed_install_leaves_no_entry_and_a_bad_log_stops_nothing(self):
        bad = self.package("../x")
        with self.assertRaises(ValueError):
            catalog.install_package(bad, self.s)
        self.assertEqual(self.h.entries(), [])
        open(self.h.file(), "w").write("not json\n[1]\n")
        catalog.install_package(self.package("1.0.0"), self.s)
        self.assertEqual(len(self.h.entries()), 1)
        os.remove(self.h.file())
        os.makedirs(self.h.file())                                  # the record cannot be written at all
        try:
            catalog.install_package(self.package("1.1.0"), self.s)
            self.assertEqual(self.s["installed"]["hm"]["version"], "1.1.0")
        finally:
            os.rmdir(self.h.file())

    def test_linked_folders_and_older_installs_are_picked_up(self):
        d = tempfile.mkdtemp()
        man = os.path.join(d, "mod.json")
        json.dump({"schema": 1, "id": "dev", "name": "Dev", "version": "1.0.0"}, open(man, "w"))
        self.s["installed"]["dev"] = {"version": "1.0.0", "dir": d, "name": "Dev", "linked": True}
        self.assertFalse(self.h.sync(self.s))
        self.assertFalse(self.h.sync(self.s))                           # noted once, not every time
        self.assertEqual([e["action"] for e in self.h.entries()], ["noted"])
        json.dump({"schema": 1, "id": "dev", "name": "Dev", "version": "1.2.0"}, open(man, "w"))
        self.assertTrue(self.h.sync(self.s))
        self.assertEqual(self.s["installed"]["dev"]["version"], "1.2.0")
        self.assertEqual(self.h.entries()[-1]["action"], "updated")

    def test_the_timeline_says_what_you_had_and_until_when(self):
        from unittest import mock
        stamps = iter(["2026-01-01 10:00", "2026-02-02 11:00", "2026-03-03 12:00"])
        with mock.patch.object(self.h.time, "strftime", side_effect=lambda *_: next(stamps)):
            self.h.installed("m", "My Mod", None, "1.0.0", "catalog")
            self.h.installed("m", "My Mod", "1.0.0", "1.1.0", "catalog")
            self.h.removed("m", "My Mod", "1.1.0")
        removed, updated, first = self.h.timeline()
        self.assertEqual(updated["detail"], "You had v1.0.0 from 2026-01-01 10:00 until 2026-02-02 11:00.")
        self.assertEqual(removed["detail"], "You had v1.1.0 from 2026-02-02 11:00 until 2026-03-03 12:00.")
        self.assertEqual(first["detail"], "First recorded install, 2026-01-01 10:00.")

    def test_the_history_window(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        from sgmm import gui, paths
        for n in range(9):
            self.h.installed("m", "My Mod", "1.%d" % n, "1.%d" % (n + 1), "catalog")
        state.save(self.s)
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        json.dump({"schema": 1, "mods": []}, open(cat, "w"))
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()
            a.update()
            a.history_button.cmd()
            a.update()
            box = a.modal.box

            def texts():
                return [box.itemcget(i, "text") for i in box.find_all() if box.type(i) == "text"]
            self.assertIn("Updated v1.8 \u2192 v1.9", texts())               # newest first
            self.assertNotIn("Updated v1.0 \u2192 v1.1", texts())
            for _ in range(20):
                box.event_generate("<MouseWheel>", delta=-120)
            a.update()
            self.assertIn("Updated v1.0 \u2192 v1.1", texts())
            a.modal.close()
            self.assertIsNone(a.modal)
        finally:
            a.destroy()
            paths.save_config(before)

    def test_the_record_stays_small(self):
        from unittest import mock
        with mock.patch.object(self.h, "MAX_BYTES", 2000), mock.patch.object(self.h, "KEEP", 5):
            for n in range(60):
                self.h.installed("m", "M", None, "1.%d" % n, "file")
        self.assertLessEqual(os.path.getsize(self.h.file()), 2200)
        self.assertEqual(self.h.entries()[-1]["to"], "1.59")


TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools")


@unittest.skipUnless(shutil.which("git") and os.path.isfile(os.path.join(TOOLS, "version.py")), "needs git and tools/")
class VersionsFromGit(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, TOOLS)
        import version
        self.v = version
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q")
        self.write(".gitignore", "build/\n")

    def tearDown(self):
        sys.path.remove(TOOLS)

    def git(self, *args):
        import subprocess
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false"] + list(args), check=True, stdout=subprocess.DEVNULL)

    def write(self, name, text):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)

    def commit(self, message):
        self.write("f.txt", message)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def test_message_prefixes(self):
        for message, how in (("feat: x", "major"), ("feat-thingy", "major"), ("Feature x", "major"),
                             ("feat(menu): x", "major"), ("fix abc", "minor"), ("FIX: abc", "minor"),
                             ("patch: xyz", "patch"), ("fixed a typo", "patch"), ("tidy up", "patch")):
            self.assertEqual(self.v.level(message), how, message)

    def test_each_commit_raises_the_version(self):
        self.commit("patch: first")
        self.assertEqual(self.v.describe(self.repo)[0], "0.0.1")
        self.git("tag", "v1.1.0")
        self.assertEqual(self.v.describe(self.repo)[0], "1.1.0")          # a tag states it outright
        for message, expected in (("patch: a", "1.1.1"), ("fix b", "1.2.0"), ("chore", "1.2.1"),
                                  ("feat-c", "2.0.0"), ("fix: d", "2.1.0")):
            self.commit(message)
            self.assertEqual(self.v.describe(self.repo)[0], expected, message)
        self.write("f.txt", "not committed")
        self.assertEqual(self.v.describe(self.repo)[0], "2.1.0+dev")
        self.assertTrue(catalog.newer("2.1.0+dev", "2.1.0"))
        self.assertTrue(catalog.newer("2.1.1", "2.1.0+dev"))

    def test_a_folder_without_its_own_repository_is_refused(self):
        with self.assertRaises(SystemExit):
            self.v.describe(tempfile.mkdtemp())
        inner = os.path.join(self.repo, "sub")
        os.makedirs(inner)
        self.commit("patch: x")
        with self.assertRaises(SystemExit):
            self.v.describe(inner)

    def test_packaging_stamps_the_version_and_lists_older_ones(self):
        import subprocess
        folder = os.path.join(self.repo, "mod")
        os.makedirs(folder)
        manifest = {"schema": 1, "id": "vm", "name": "VM", "version": "0", "ops": []}
        with open(os.path.join(folder, "mod.json"), "w") as f:
            json.dump(manifest, f)
        dist = tempfile.mkdtemp()

        def package():
            subprocess.run([sys.executable, os.path.join(TOOLS, "make_package.py"), folder, "--dist", dist,
                            "--repo", self.repo], check=True, stdout=subprocess.DEVNULL)
            with open(os.path.join(dist, "catalog.json")) as f:
                return json.load(f)["mods"][0]
        self.commit("patch: a")
        self.git("tag", "v1.0.0")
        self.assertEqual(package()["version"], "1.0.0")
        self.assertFalse(self.v.dirty(self.repo))                  # packaging changes nothing that git tracks
        self.write("f.txt", "editing")
        self.assertEqual(package()["version"], "1.0.0+dev")
        self.commit("fix: b")
        entry = package()
        self.assertEqual(entry["version"], "1.1.0")
        self.assertEqual([v["version"] for v in entry["versions"]], ["1.0.0"])      # the test build is gone
        self.assertEqual(entry["changelog"][0], {"version": "1.1.0", "message": "fix: b"})
        self.assertEqual(sorted(os.listdir(os.path.join(dist, "mods", "vm"))), ["1.0.0", "1.1.0"])
        cat = catalog.fetch_catalog({"catalog_url": os.path.join(dist, "catalog.json")})
        old = cat["mods"][0]["versions"][0]
        self.assertTrue(os.path.isfile(old["package"]["url"]))
        # Meridian's fingerprint: the catalog's content_sha256 is the hash of the mod.json inside the package,
        # i.e. what a player who installed that package computes (meridian/docs/JOINING.md)
        from sgmm import fingerprint
        import zipfile
        for record, ver in ((entry, "1.1.0"), (old, "1.0.0")):
            with zipfile.ZipFile(os.path.join(dist, "mods", "vm", ver, "vm-%s.zip" % ver)) as z:
                packed = json.loads(z.read("mod.json").decode("utf-8"))
            self.assertEqual(record["content_sha256"], fingerprint.content_hash(packed))
        self.assertNotEqual(entry["content_sha256"], old["content_sha256"])
        # the hot-load stubs' names: only mods with "lua" ops list them
        self.assertNotIn("scripts", entry)
        sys.path.insert(0, TOOLS)
        import make_package
        self.assertEqual(make_package.lua_names({"ops": [{"op": "lua", "name": "Meridian"}, {"op": "overlay"}]}),
                         ["Meridian"])


class Fingerprints(unittest.TestCase):
    """Meridian's mod fingerprint (sgmm/fingerprint.py, meridian/docs/JOINING.md)."""
    MANIFEST = {"schema": 1, "id": "demo", "name": "Démo", "version": "1.2.0", "side": "both",
                "ops": [{"op": "lua", "name": "Demo", "from": "lua"}],
                "files": [{"path": "lua/Scripts/main.lua", "size": 5, "sha256": "a" * 64}]}
    # written down: if this changes, every player's fingerprints change with it - bump the Meridian protocol
    HASH = "cc382e7bb5722d6e3c1dba87370c279288e909ce56f8b7bc11ffcc3f1af3ad2e"

    def test_the_hash_is_fixed_and_ignores_key_order_and_formatting(self):
        from sgmm import fingerprint
        self.assertEqual(fingerprint.content_hash(self.MANIFEST), self.HASH)
        shuffled = json.loads(json.dumps(dict(reversed(list(self.MANIFEST.items()))), indent=4))
        self.assertEqual(fingerprint.content_hash(shuffled), self.HASH)

    def test_any_change_to_a_file_an_op_or_the_version_changes_it(self):
        from sgmm import fingerprint
        for change in (lambda m: m["files"][0].update(sha256="b" * 64), lambda m: m["ops"][0].update(name="X"),
                       lambda m: m.update(version="1.2.1")):
            m = json.loads(json.dumps(self.MANIFEST))
            change(m)
            self.assertNotEqual(fingerprint.content_hash(m), self.HASH)

    def test_matching_a_fingerprint_from_another_player(self):
        from sgmm import fingerprint
        short = fingerprint.short(self.HASH)
        self.assertEqual(len(short), 32)
        self.assertTrue(fingerprint.matches(self.HASH, short.upper()))
        self.assertTrue(fingerprint.matches(self.HASH, self.HASH))
        for bad in ("", "cc382e7b", short[:-1], "z" * 32, None, "../../" + short, short[:-1] + "0"):
            self.assertFalse(fingerprint.matches(self.HASH, bad), bad)

    def test_a_manifest_without_a_file_list_is_refused(self):
        from sgmm import fingerprint
        for bad in ({"id": "x"}, None, [], {"files": "x"}):
            with self.assertRaises(ValueError):
                fingerprint.content_hash(bad)


class SwitchingVersions(unittest.TestCase):
    def setUp(self):
        from sgmm import history
        if os.path.isfile(history.file()):
            os.remove(history.file())
        shutil.rmtree(os.path.join(state.mods_dir(), "sw"), ignore_errors=True)
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={})
        self.dist = tempfile.mkdtemp()

    def package(self, version, extra=None):
        zp = os.path.join(self.dist, "sw-%s.zip" % version)
        man = dict({"schema": 1, "id": "sw", "name": "Switch", "version": version}, **(extra or {}))
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("mod.json", json.dumps(man))
        return zp

    def remote(self, latest, *older):
        def record(v):
            zp = self.package(v)
            return {"id": "sw", "version": v, "package": {"url": zp, "sha256": catalog.sha256_file(zp), "size": 9}}
        return {"sw": dict(record(latest), versions=[record(v) for v in older])}

    def folder(self, version):
        d = os.path.join(state.mods_dir(), "sw", version)
        return os.path.isdir(d)

    def test_updating_keeps_the_two_previous_versions(self):
        for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0"):
            catalog.install_package(self.package(v), self.s)
        self.assertEqual(self.s["installed"]["sw"]["kept"], ["1.2.0", "1.1.0"])
        self.assertEqual([self.folder(v) for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0")], [False, True, True, True])

    def test_roll_back_holds_and_choosing_the_latest_releases(self):
        catalog.install_package(self.package("1.0.0"), self.s)
        catalog.install_package(self.package("2.0.0"), self.s)
        remote = self.remote("2.0.0")
        self.assertEqual([(c["version"], c["where"]) for c in catalog.choices(self.s, remote, "sw")],
                         [("2.0.0", "current"), ("1.0.0", "disk")])
        self.assertEqual(catalog.switch(self.s, {}, "sw", "1.0.0"), "1.0.0")          # works offline
        info = self.s["installed"]["sw"]
        self.assertTrue(info["held"])
        self.assertEqual(info["kept"], ["2.0.0"])
        self.assertEqual(catalog.updates(self.s, remote), [])                         # no nagging
        catalog.switch(self.s, remote, "sw", "2.0.0")
        self.assertNotIn("held", self.s["installed"]["sw"])
        self.assertEqual(self.s["installed"]["sw"]["kept"], ["1.0.0"])
        from sgmm import history
        self.assertEqual([e["action"] for e in history.entries("sw")][-2:], ["downgraded", "updated"])

    def test_an_older_version_can_be_downloaded(self):
        catalog.install_package(self.package("3.0.0"), self.s)
        remote = self.remote("3.0.0", "2.0.0", "1.0.0")
        self.assertEqual([c["where"] for c in catalog.choices(self.s, remote, "sw")],
                         ["current", "download", "download"])
        catalog.switch(self.s, remote, "sw", "2.0.0")
        self.assertEqual(self.s["installed"]["sw"]["version"], "2.0.0")
        self.assertTrue(self.s["installed"]["sw"]["held"])
        self.assertEqual(self.s["installed"]["sw"]["kept"], ["3.0.0"])
        catalog.switch(self.s, remote, "sw", "1.0.0")                                  # older still: held
        self.assertTrue(self.s["installed"]["sw"]["held"])
        with self.assertRaises(KeyError):
            catalog.switch(self.s, remote, "sw", "9.9.9")

    def test_a_wrong_download_changes_nothing(self):
        catalog.install_package(self.package("2.0.0"), self.s)
        remote = self.remote("2.0.0", "1.0.0")
        remote["sw"]["versions"][0]["version"] = "1.5.0"                    # the zip says 1.0.0
        with self.assertRaises(ValueError):
            catalog.switch(self.s, remote, "sw", "1.5.0")
        self.assertEqual(self.s["installed"]["sw"]["version"], "2.0.0")

    def test_a_damaged_kept_copy_is_not_used(self):
        digest = hashlib.sha256(b"good").hexdigest()
        zp = os.path.join(self.dist, "f.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("mod.json", json.dumps({"schema": 1, "id": "sw", "name": "S", "version": "1.0.0",
                                               "files": [{"path": "a.bin", "sha256": digest, "size": 4}]}))
            z.writestr("a.bin", b"good")
        catalog.install_package(zp, self.s)
        catalog.install_package(self.package("2.0.0"), self.s)
        with open(os.path.join(state.mods_dir(), "sw", "1.0.0", "a.bin"), "wb") as f:
            f.write(b"bad!")
        with self.assertRaises(ValueError):
            catalog.switch(self.s, {}, "sw", "1.0.0")
        self.assertEqual(self.s["installed"]["sw"]["version"], "2.0.0")

    def test_a_linked_folder_is_remembered_and_never_deleted(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "mod.json"), "w") as f:
            json.dump({"schema": 1, "id": "sw", "name": "S", "version": "2.0.0"}, f)
        catalog.install_folder(d, self.s)
        remote = self.remote("2.0.0", "1.0.0")
        catalog.switch(self.s, remote, "sw", "1.0.0")
        info = self.s["installed"]["sw"]
        self.assertEqual((info["version"], info["link"], info["held"]), ("1.0.0", os.path.abspath(d), True))
        self.assertIn(catalog.FOLDER, [c["key"] for c in catalog.choices(self.s, remote, "sw")])
        catalog.switch(self.s, remote, "sw", catalog.FOLDER)
        self.assertTrue(self.s["installed"]["sw"]["linked"])
        catalog.remove("sw", self.s)
        self.assertTrue(os.path.isfile(os.path.join(d, "mod.json")))
        self.assertFalse(os.path.exists(os.path.join(state.mods_dir(), "sw")))

    def test_removing_a_mod_removes_its_kept_versions(self):
        for v in ("1.0.0", "2.0.0"):
            catalog.install_package(self.package(v), self.s)
        catalog.remove("sw", self.s)
        self.assertFalse(os.path.exists(os.path.join(state.mods_dir(), "sw")))

    def test_the_command_line(self):
        for v in ("1.0.0", "2.0.0"):
            catalog.install_package(self.package(v), self.s)
        state.save(self.s)
        out = []
        cli.do_switch("sw", "1.0.0", out.append, remote={})
        self.assertEqual(state.load()["installed"]["sw"]["version"], "1.0.0")
        self.assertIn("held", out[-1])

    def test_the_versions_window(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import details, gui, paths
        catalog.install_package(self.package("1.0.0"), self.s)
        catalog.install_package(self.package("2.0.0"), self.s)
        other = tempfile.mkdtemp()                                     # an enabled mod that needs sw 2.0.0
        with open(os.path.join(other, "mod.json"), "w") as f:
            json.dump({"schema": 1, "id": "user", "name": "User", "version": "1",
                       "dependencies": [{"id": "sw", "version": "2.0.0"}]}, f)
        catalog.install_folder(other, self.s)
        self.s["enabled"] = ["sw", "user"]
        state.save(self.s)
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        with open(cat, "w") as f:
            json.dump({"schema": 1, "mods": []}, f)
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[],
                               auto_apply=False))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()
            end = time.time() + 1.5
            while time.time() < end:
                a.update()
            card = a.cards["sw"]
            self.assertTrue(card.find_withtag("version"))
            self.assertFalse(a.cards["user"].find_withtag("version"))        # nothing else to pick
            self.assertTrue(a.version_rows(state.load(), "sw")[1]["problem"].startswith("Too old for User"))
            s = state.load()
            s["enabled"] = ["sw"]
            state.save(s)
            a.on_versions("sw")
            a.update()
            box = a.modal.box
            texts = [box.itemcget(i, "text") for i in box.find_all() if box.type(i) == "text"]
            self.assertIn("Roll back", texts)
            a.modal.pick("1.0.0")
            end = time.time() + 5
            while (a.busy or state.load()["installed"]["sw"]["version"] != "1.0.0") and time.time() < end:
                a.update()
                time.sleep(0.01)
            a.update()
            s = state.load()
            self.assertEqual(s["installed"]["sw"]["version"], "1.0.0")
            self.assertEqual(details.status(s, {}, "sw", {})[0], "Enabled \u00b7 version held")
            self.assertIsNone(a.modal)
        finally:
            a.destroy()
            paths.save_config(before)


class ModHistory(unittest.TestCase):
    def test_notes_cover_the_versions_between(self):
        from sgmm import history
        log = {"1.0.0": ["start"], "1.0.1": ["patch: a"], "1.1.0": ["fix: b"]}

        def notes(old, new, action="updated"):
            return [v for v, _m in history.notes({"from": old, "to": new, "action": action}, log)]
        self.assertEqual(notes("1.0.0", "1.1.0"), ["1.1.0", "1.0.1"])
        self.assertEqual(notes("1.1.0", "1.0.0", "downgraded"), ["1.1.0", "1.0.1"])
        self.assertEqual(notes(None, "1.0.1", "installed"), ["1.0.1"])
        self.assertEqual(notes(None, "1.0.1+dev", "installed"), ["1.0.1"])
        self.assertEqual(notes("1.0.1+dev", "1.1.0"), ["1.1.0"])
        self.assertEqual(notes("1.1.0", "1.1.0+dev"), [])
        self.assertEqual(notes("1.1.0", None, "removed"), [])

    def test_notes_come_from_the_catalog_and_local_copies(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "mod.json"), "w") as f:
            json.dump({"schema": 1, "id": "cl", "name": "C", "version": "1.0.1",
                       "changelog": [{"version": "1.0.1", "message": "patch: a"}, "junk", {"version": 2}]}, f)
        s = state.load()
        s.update(installed={}, enabled=[])
        catalog.install_folder(d, s)
        remote = {"cl": {"id": "cl", "version": "1.1.0", "package": {"url": "x"},
                         "changelog": [{"version": "1.1.0", "message": "fix: b"},
                                       {"version": "1.0.1", "message": "patch: a"}]}}
        self.assertEqual(catalog.changelog(s, remote, "cl"), {"1.1.0": ["fix: b"], "1.0.1": ["patch: a"]})

    def test_preview_fades_and_opens_the_full_record(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui, history, paths
        if os.path.isfile(history.file()):
            os.remove(history.file())
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "mod.json"), "w") as f:
            json.dump({"schema": 1, "id": "hv", "name": "Hist", "version": "1.0.9",
                       "changelog": [{"version": "1.0.%d" % n, "message": "patch: change %d" % n} for n in range(10)]},
                      f)
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        catalog.install_folder(d, s)
        for n in range(1, 10):
            history.installed("hv", "Hist", "1.0.%d" % (n - 1), "1.0.%d" % n, "folder")
        state.save(s)
        self.assertEqual(len(history.lines("hv")), 3)
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        with open(cat, "w") as f:
            json.dump({"schema": 1, "mods": []}, f)
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def pump():
                end = time.time() + 0.8
                while time.time() < end:
                    a.update()
            a.geometry("%dx%d" % (a.art.px(900), a.art.px(700)))
            pump()
            a.select("hv")
            pump()
            card = a.cards["hv"]
            self.assertTrue(card.find_withtag("fade"))
            a.on_mod_history("hv")
            pump()
            view = a.modal.view
            texts = [view.itemcget(i, "text") for i in view.find_all() if view.type(i) == "text"]
            self.assertEqual(len(view.find_withtag("head")), 10)
            self.assertIn("1.0.9   patch: change 9", texts)
            self.assertGreater(a.modal.total, a.modal.shown)
            a.modal.box.event_generate("<MouseWheel>", delta=120)
            a.update()
            self.assertEqual(view.canvasy(0), 0)                       # already at the top
            for _ in range(60):
                a.modal.box.event_generate("<MouseWheel>", delta=-120)
            pump()                                                     # it glides there
            self.assertEqual(view.canvasy(0), a.modal.total - a.modal.shown)
            a.modal.close()
            self.assertIsNone(a.modal)
        finally:
            a.destroy()
            paths.save_config(before)


class Scrolling(unittest.TestCase):
    def test_the_mod_list_cannot_be_scrolled_past_its_ends(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui, paths
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        for n in range(2):
            d = tempfile.mkdtemp()
            with open(os.path.join(d, "mod.json"), "w") as f:
                json.dump({"schema": 1, "id": "sc%d" % n, "name": "Scroll %d" % n, "version": "1"}, f)
            catalog.install_folder(d, s)
        state.save(s)
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        with open(cat, "w") as f:
            json.dump({"schema": 1, "mods": []}, f)
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def pump():
                end = time.time() + 0.8
                while time.time() < end:
                    a.update()
            a.geometry("%dx%d" % (a.art.px(900), a.art.px(900)))         # room to spare below two cards
            pump()
            self.assertLess(a.inner.winfo_reqheight(), a.list.winfo_height())
            for step in (-20, 20):
                a.list.yview_scroll(step, "units")
                a.update()
                self.assertEqual(a.list.canvasy(0), 0)
            s = state.load()                                              # now more cards than fit
            for n in range(2, 14):
                s["installed"]["sc%d" % n] = dict(s["installed"]["sc0"])
            state.save(s)
            a.draw_cards()
            pump()
            a.list.yview_scroll(-20, "units")
            a.update()
            self.assertEqual(a.list.canvasy(0), 0)
            a.list.yview_scroll(500, "units")
            a.update()
            self.assertEqual(a.list.canvasy(0), a.inner.winfo_reqheight() - a.list.winfo_height())
        finally:
            a.destroy()
            paths.save_config(before)


class Appearance(unittest.TestCase):
    """The sliders button's choices, and the places that stay put on the mod cards."""

    def setUp(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        from sgmm import paths
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={})
        for n in range(12):
            d = tempfile.mkdtemp()
            man = {"schema": 1, "id": "lk%d" % n, "name": "Look %d" % n, "version": "1"}
            if n % 2:
                man["options"] = {"on": {"label": "On", "type": "bool", "default": True}}
            with open(os.path.join(d, "mod.json"), "w") as f:
                json.dump(man, f)
            catalog.install_folder(d, s)
        state.save(s)
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        with open(cat, "w") as f:
            json.dump({"schema": 1, "mods": []}, f)
        self.before = paths.load_config()
        paths.save_config(dict(self.before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[], look={}))
        from sgmm import gui
        self.app = gui.App()
        if self.app.setup:
            self.app.setup.destroy()
            self.app.setup = None
        self.app.geometry("%dx%d" % (self.app.art.px(900), self.app.art.px(760)))
        self.pump()

    def tearDown(self):
        from sgmm import look, paths
        self.app.destroy()
        look.apply({key: False for key, _label, _note in look.CHOICES})      # the palette is shared by every window
        paths.save_config(self.before)

    def pump(self, seconds=0.6):
        import time
        end = time.time() + seconds
        while time.time() < end:
            self.app.update()
            time.sleep(0.01)

    def places(self, kind):
        """x of the first item of that kind on every card that has one."""
        found = []
        for card in self.app.cards.values():
            items = card.find_withtag(kind) if kind != "priority" else [
                i for i in card.find_all() if card.type(i) == "text"
                and card.itemcget(i, "text").startswith("Priority")]
            if items:
                found.append(int(card.coords(items[0])[0]))
        return found

    def test_the_priority_arrows_line_up_with_or_without_options(self):
        self.assertEqual(len(self.places("priority")), 12)
        self.assertEqual(len(set(self.places("priority"))), 1)
        self.assertEqual(len(self.places("icon-options")), 6)
        self.assertEqual(len(set(self.places("icon-remove"))), 1)

    def test_an_update_button_does_not_move_them(self):
        s = state.load()
        s["installed"]["lk3"]["linked"] = False
        state.save(s)
        self.app.remote = {"lk3": {"id": "lk3", "name": "Look 3", "version": "2", "package": {"size": 5}}}
        self.app.refresh()
        self.pump(0.3)
        self.assertEqual(len(set(self.places("priority"))), 1)

    def test_choices_are_saved_and_applied_to_the_open_window(self):
        from sgmm import gui, look
        a = self.app
        a.filters.search.var.set("Look 1")
        a.toggle_log()
        a.log("kept across the change")
        self.pump()
        plain, family = gui.BG, a.f_body.actual("family")
        a.look_menu.open()
        self.assertTrue(a.look_menu.is_open())
        for key in ("high_contrast", "mono_font"):
            a.look_menu.switch(key)
            self.pump()
            self.assertTrue(look.load()[key])
            self.assertTrue(a.look_menu.is_open())                 # still there for the next switch
        self.assertEqual(gui.BG, look.HIGH["BG"])
        self.assertEqual(a.cget("bg"), look.HIGH["BG"])
        self.assertEqual(gui.Btn.STYLES["ghost"][0], look.HIGH["BG"])
        self.assertNotEqual(a.f_body.actual("family"), family)
        self.assertTrue(a.f_body.metrics("fixed"))
        self.assertEqual(a.filters.query, "Look 1")
        self.assertEqual(sorted(a.cards), ["lk1", "lk10", "lk11"])
        self.assertTrue(a.show_log)
        self.assertIn("kept across the change", a.log_box.get("1.0", "end"))
        for key in ("high_contrast", "mono_font"):
            a.look_menu.switch(key)
            self.pump()
        self.assertEqual(gui.BG, plain)
        self.assertEqual(a.f_body.actual("family"), family)

    def test_a_long_history_fades_only_where_there_is_more(self):
        from sgmm import dialogs
        events = [{"headline": "Updated v%d" % n, "action": "updated", "time": "", "notes": [(str(n), "note")]}
                  for n in range(20)]
        a = self.app
        a.look["smooth_scroll"] = False                        # in jumps, so each notch has landed when checked
        a.modal = popup = dialogs.ModHistoryDialog(a, "Look 1", events)
        self.pump(0.3)

        def shown():
            return [popup.view.itemcget(item, "state") == "normal" for _y, item in popup.fades]

        def wheel(notches):
            for _ in range(abs(notches)):
                popup._wheel(type("Wheel", (), {"delta": -120 if notches > 0 else 120})())
            self.pump(0.3)
        self.assertEqual(shown(), [False, True])
        wheel(1)
        self.assertEqual(shown(), [True, True])
        wheel(100)
        self.assertEqual(shown(), [True, False])
        # the background and the fades stay put while the cards move
        top = popup.view.canvasy(0)
        self.assertEqual(popup.view.coords(popup.backdrop), [0, top])
        for from_y, item in popup.fades:
            self.assertEqual(popup.view.coords(item), [0, top + from_y])
        popup.close()

    def test_pointing_at_the_sliders_button_settles(self):
        """Its hover effect once redrew the button under the pointer, which counted as entering it again, forever."""
        from unittest import mock
        from sgmm import look_menu
        a, calls = self.app, []
        real = look_menu.LookMenu._hover

        def counted(menu, on):
            calls.append(on)
            if len(calls) < 50:                    # so that a loop fails the test instead of hanging it
                real(menu, on)
        with mock.patch.object(look_menu.LookMenu, "_hover", counted):
            a.restyle()                            # a button made while the method is counted
            self.pump()
            x, y, w, h = a.look_menu.place.box[1:]
            for point in ((x + w // 2, y + h // 2), (5, 5)):
                a.head.event_generate("<Motion>", x=point[0], y=point[1], when="tail")
                self.pump(0.3)
        self.assertEqual(calls, [True, False])

    def test_smooth_scrolling_is_on_until_switched_off(self):
        from sgmm import look
        self.assertEqual(self.app.look, {"smooth_scroll": True, "mono_font": False, "high_contrast": False})
        look.save("smooth_scroll", False)
        self.assertFalse(look.load()["smooth_scroll"])

    def test_smooth_scrolling_glides_to_where_a_jump_would_land_and_stops(self):
        a = self.app
        a.look["smooth_scroll"] = False
        a.scroller.wheel(-120)
        a.update()
        jumped = a.list.canvasy(0)
        self.assertGreater(jumped, 0)
        a.view_changed()
        self.pump(0.3)
        a.look["smooth_scroll"] = True
        a.scroller.wheel(-120)
        a.update()
        self.assertLess(a.list.canvasy(0), jumped)                  # on its way
        self.pump()
        self.assertLessEqual(abs(a.list.canvasy(0) - jumped), 2)
        self.assertIsNone(a.scroller.job)
        for delta, end in ((120000, 0), (-120000, a.inner.winfo_reqheight() - a.list.winfo_height())):
            a.scroller.wheel(delta)
            self.pump(1.0)
            self.assertLessEqual(abs(a.list.canvasy(0) - end), 1)
            self.assertIsNone(a.scroller.job)


class Footer(unittest.TestCase):
    def test_the_apply_state_is_never_squeezed(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui, paths
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        with open(cat, "w") as f:
            json.dump({"schema": 1, "mods": []}, f)
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=cat, game_dir=tempfile.mkdtemp(), extra_catalogs=[]))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()
            a.geometry("%dx%d" % (a.art.px(900), a.art.px(760)))        # the narrowest the window goes
            for dirty, applied in ((False, True), (True, False)):
                a.dirty, a.applied_ok = dirty, applied
                a.refresh()
                end = time.time() + 0.8
                while time.time() < end:
                    a.update()
                self.assertTrue(a.dirty_lbl.cget("text"))
                self.assertGreaterEqual(a.dirty_lbl.winfo_width(), a.dirty_lbl.winfo_reqwidth())
                self.assertGreaterEqual(a.history_button.winfo_width(), a.history_button.winfo_reqwidth())
        finally:
            a.destroy()
            paths.save_config(before)


class RemovingEverything(unittest.TestCase):
    """Against a FAKE game folder (with an exe, so that the real install is never looked for)."""

    def setUp(self):
        from sgmm import paths
        self.paths = paths
        self.before = paths.load_config()
        self.game = tempfile.mkdtemp()
        os.makedirs(paths.paks_dir(self.game))
        os.makedirs(os.path.dirname(paths.exe_path(self.game)))
        with open(paths.exe_path(self.game), "wb") as f:
            for off in exepatch.SITES:
                f.seek(off)
                f.write(exepatch.PATCHED)
        cat = os.path.join(tempfile.mkdtemp(), "catalog.json")
        with open(cat, "w") as f:
            json.dump({"schema": 1, "mods": []}, f)
        paths.save_config(dict(self.before, catalog_url=cat, game_dir=self.game, extra_catalogs=[], auto_apply=False))
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={}, scripts=[], deployed={})
        self.source = self.folder("authored", tempfile.mkdtemp())          # linked: the author's own files
        catalog.install_folder(self.source, s)
        package = os.path.join(tempfile.mkdtemp(), "packed.zip")
        with zipfile.ZipFile(package, "w") as z:
            z.writestr("mod.json", json.dumps({"schema": 1, "id": "packed", "name": "Packed", "version": "1.0"}))
        catalog.install_package(package, s)
        s["enabled"] = ["authored", "packed"]
        state.save(s)
        self.junk = [os.path.join(paths.sub(*parts), "junk.bin")
                     for parts in (("mods",), ("cache", "downloads"), ("cache", "base"), ("build",))]
        self.kept = os.path.join(paths.sub("backups", "exe"), "backup.exe")
        for path in self.junk + [self.kept]:
            with open(path, "wb") as f:
                f.write(bytes(1000))

    def tearDown(self):
        self.paths.save_config(self.before)

    @staticmethod
    def folder(mid, d):
        with open(os.path.join(d, "mod.json"), "w") as f:
            json.dump({"schema": 1, "id": mid, "name": mid.title(), "version": "1.0"}, f)
        return d

    def test_deleting_erases_the_mods_but_not_authors_folders_or_the_exe_backup(self):
        copy = state.load()["installed"]["packed"]["dir"]
        self.assertGreaterEqual(cli.delete_size(), 4000)
        cli.do_delete_all(lambda _m: None)
        self.assertEqual(state.load()["installed"], {})
        self.assertEqual(state.load()["enabled"], [])
        self.assertFalse(os.path.exists(copy))
        self.assertEqual([p for p in self.junk if os.path.exists(p)], [])
        self.assertTrue(os.path.exists(os.path.join(self.source, "mod.json")))
        self.assertTrue(os.path.exists(self.kept))
        self.assertEqual(cli.delete_size(), 0)

    def test_nothing_is_deleted_if_the_game_cannot_be_cleared(self):
        real = compose.refuse_while_running

        def running():
            raise compose.ComposeError(compose.LOCKED)
        compose.refuse_while_running = running
        try:
            with self.assertRaises(compose.ComposeError):
                cli.do_delete_all(lambda _m: None)
        finally:
            compose.refuse_while_running = real
        self.assertEqual(len(state.load()["installed"]), 2)
        self.assertTrue(all(os.path.exists(p) for p in self.junk))

    def test_the_popups(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        import time
        from sgmm import gui
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()

            def until(condition):
                end = time.time() + 20
                while time.time() < end:
                    a.update()
                    if condition():
                        return
                    time.sleep(0.02)
                self.fail("timed out")

            def click(tag):
                box = a.modal.box
                x1, y1, x2, y2 = box.bbox(tag)
                point = {"x": (x1 + x2) // 2, "y": (y1 + y2) // 2}
                for event in ("<Motion>", "<Button-1>", "<ButtonRelease-1>"):
                    box.event_generate(event, **point)
                a.update()

            def texts():
                box = a.modal.box
                return [box.itemcget(i, "text") for i in box.find_all() if box.type(i) == "text"]
            until(lambda: not a.busy)
            a.on_remove("packed")                                  # nothing needs it: the themed question
            self.assertIn("Do you want to remove this mod?", texts())
            click("cancel")
            self.assertEqual(len(state.load()["installed"]), 2)
            a.on_uninstall_all()
            self.assertIn("Delete From Disk", texts())
            self.assertIn("v1.0 \u00b7 linked folder, never deleted", texts())
            self.assertEqual(a.modal.chosen, {"exe": False, "launcher": False})
            click("extra_exe_switch")
            self.assertTrue(a.modal.chosen["exe"])
            click("extra_exe_switch")
            click("delete")                                        # asks once more
            self.assertIn("Delete All", texts())
            click("cancel")
            self.assertEqual(len(state.load()["installed"]), 2)
            a.on_uninstall_all()
            click("yes")                                           # out of the game only
            until(lambda: not a.busy)
            self.assertEqual(len(state.load()["installed"]), 2)
            a.on_uninstall_all()
            click("delete")
            click("yes")
            until(lambda: not a.busy and not state.load()["installed"])
            until(lambda: not a.busy)
        finally:
            a.destroy()


class Gui(unittest.TestCase):
    """Drives the real window against a FAKE game folder (never the real install): click Install on a catalog card."""

    def setUp(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        from sgmm import paths
        self.paths = paths
        d = tempfile.mkdtemp()
        man = {"schema": 1, "id": "gui-t", "name": "Gui T", "version": "1.0", "ops": []}
        zp = os.path.join(d, "gui-t.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("mod.json", json.dumps(man))
        json.dump({"schema": 1, "mods": [{"id": "gui-t", "name": "Gui T", "version": "1.0", "description": "x",
                                          "package": {"url": "gui-t.zip", "sha256": catalog.sha256_file(zp)}}]},
                  open(os.path.join(d, "catalog.json"), "w"))
        game = os.path.join(d, "game")                         # fake install: an (empty) exe and a Paks folder
        os.makedirs(os.path.join(game, "PortalWars", "Binaries", "Win64"))
        os.makedirs(os.path.join(game, "PortalWars", "Content", "Paks"))
        open(os.path.join(game, paths.EXE_REL), "wb").close()
        self.cfg_before = paths.load_config()
        cfg = dict(self.cfg_before)
        cfg.update(catalog_url=os.path.join(d, "catalog.json"), game_dir=game, extra_catalogs=[], auto_apply=True)
        paths.save_config(cfg)
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, deployed={})
        state.save(s)

    def tearDown(self):
        self.paths.save_config(self.cfg_before)

    def click_install(self, a):
        import time
        for _ in range(150):                                    # wait for the catalog to load into the cards
            a.update()
            if "gui-t" in a.remote:
                break
            time.sleep(0.1)
        a.show_tab("store")
        a.refresh()
        a.update()
        btns = []

        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, gui.Btn):
                    btns.append(c)
                walk(c)
        from sgmm import gui
        walk(a.inner)
        next(b for b in btns if b.itemcget(b.txt, "text") == "Install").cmd()
        for _ in range(300):
            a.update()
            if "gui-t" in state.load()["installed"] and not a.busy:
                break
            time.sleep(0.1)
        a.update()

    def test_update_bar_dismisses_for_this_run_only_and_updates_all(self):
        import time
        from sgmm import gui
        s = state.load()
        s["installed"]["gui-t"] = {"version": "0.1", "dir": tempfile.mkdtemp(), "name": "Gui T"}
        json.dump({"schema": 1, "id": "gui-t", "name": "Gui T", "version": "0.1", "ops": []},
                  open(os.path.join(s["installed"]["gui-t"]["dir"], "mod.json"), "w"))
        state.save(s)

        def open_app():
            a = gui.App()
            for _ in range(150):
                a.update()
                if "gui-t" in a.remote:
                    break
                time.sleep(0.1)
            a.refresh()
            a.update()
            return a

        def bar(a):
            return getattr(a, "bar", None) is not None and bool(a.bar.winfo_exists())

        a = open_app()
        try:
            self.assertTrue(bar(a))
            a.dismiss_updates()
            a.refresh()
            a.update()
            self.assertFalse(bar(a))
        finally:
            a.destroy()
        a = open_app()
        try:
            self.assertTrue(bar(a))                              # back on the next launch
            a.update_all(["gui-t"])
            for _ in range(300):
                a.update()
                if not a.busy:
                    break
                time.sleep(0.1)
            time.sleep(0.2)
            a.update()
            self.assertEqual(state.load()["installed"]["gui-t"]["version"], "1.0")
            self.assertFalse(bar(a))
        finally:
            a.destroy()

    def test_install_applies_automatically_and_says_so(self):
        from sgmm import gui
        a = gui.App()
        try:
            self.assertTrue(a.auto)                            # default: on
            self.click_install(a)
            self.assertIn("gui-t", state.load()["installed"])
            self.assertTrue(a.status_text.startswith("Applied"), a.status_text)
            self.assertFalse(a.dirty)
            self.assertIn("Applied", a.dirty_lbl.cget("text"))
        finally:
            a.destroy()

    def test_with_auto_apply_off_changes_wait_for_the_button(self):
        from sgmm import gui
        cfg = self.paths.load_config()
        cfg["auto_apply"] = False
        self.paths.save_config(cfg)
        a = gui.App()
        try:
            self.assertFalse(a.auto)
            self.click_install(a)
            self.assertIn("gui-t", state.load()["installed"])
            self.assertTrue(a.dirty)                           # still waiting
            self.assertIn("not applied", a.dirty_lbl.cget("text"))
            a.run(cli.do_apply, clears_dirty=True)             # what the Apply button does
            import time
            for _ in range(300):
                a.update()
                if not a.busy:
                    break
                time.sleep(0.1)
            a.update()
            self.assertFalse(a.dirty)
            self.assertTrue(a.status_text.startswith("Applied"), a.status_text)
        finally:
            a.destroy()


class FirstRun(unittest.TestCase):
    """The setup screen, against a FAKE game folder."""

    def setUp(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        from sgmm import paths
        self.paths = paths
        d = tempfile.mkdtemp()
        self.game = os.path.join(d, "game")
        os.makedirs(os.path.dirname(paths.exe_path(self.game)))
        os.makedirs(paths.paks_dir(self.game))
        self.write_exe(exepatch.ORIG)                           # an unknown build: patching must refuse it
        cat = os.path.join(d, "catalog.json")
        json.dump({"schema": 1, "mods": []}, open(cat, "w"))
        self.cfg_before = paths.load_config()
        paths.save_config(dict(self.cfg_before, game_dir=self.game, catalog_url=cat, extra_catalogs=[]))
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, deployed={})
        state.save(s)

    def tearDown(self):
        self.paths.save_config(self.cfg_before)

    def write_exe(self, value):
        with open(self.paths.exe_path(self.game), "wb") as f:
            for off in exepatch.SITES:
                f.seek(off)
                f.write(value)

    def wait(self, app, condition):
        import time
        end = time.time() + 15
        while time.time() < end:
            app.update()
            if condition():
                return
            time.sleep(0.02)
        self.fail("timed out")

    def test_a_patched_game_goes_straight_to_the_mod_list(self):
        from sgmm import gui
        self.write_exe(exepatch.PATCHED)
        a = gui.App()
        try:
            self.assertIsNone(a.setup)
        finally:
            a.destroy()

    def test_failure_stays_on_step_one_then_skip_open_steam_and_done(self):
        from unittest import mock
        from sgmm import gui, setup_screen
        a = gui.App()
        try:
            s = a.setup
            self.assertIsNotNone(s)
            s.press("Skip")                                      # too early: still fading in
            self.assertEqual(s.step, 1)
            self.wait(a, s.ready)
            s.press("Set up my game")
            self.wait(a, lambda: not s.working and not a.busy)
            self.assertEqual(s.step, 1)
            self.assertIn("didn", s.itemcget("message", "text"))
            s.press("Skip")
            self.wait(a, lambda: s.step == 2 and s.ready())
            with mock.patch.object(setup_screen.osdep, "open_external") as start:
                s.press("Open Steam properties")
            start.assert_called_once_with("steam://gameproperties/677620")
            self.assertEqual(a.clipboard_get(), cli.steam_launch_option())
            self.wait(a, lambda: s.opened and s.ready())
            s.press("Done")
            self.wait(a, lambda: a.setup is None)
            self.assertFalse(s.winfo_exists())
        finally:
            a.destroy()

    def test_a_successful_setup_moves_to_the_steam_step(self):
        from unittest import mock
        from sgmm import gui
        with mock.patch.object(cli.exepatch, "apply", side_effect=lambda exe: self.write_exe(exepatch.PATCHED) or "patched"):
            a = gui.App()
            try:
                s = a.setup
                self.wait(a, s.ready)
                s.press("Set up my game")
                self.wait(a, lambda: s.step == 2 and s.ready() and not a.busy)
                s.press("Skip")
                self.wait(a, lambda: a.setup is None)
            finally:
                a.destroy()

    def test_gamemode_checkbox_on_the_steam_step_and_the_main_window(self):
        """Linux with gamemoderun available (simulated): a checkbox on step 2 and a switch in the main window,
        kept in step; after the line was copied once, toggling copies the new line again."""
        from unittest import mock
        from sgmm import gui, setup_screen
        offer = {"offered": True, "on": False}

        def setter(line):           # like the real one: the saved choice is what the next offer reports
            return lambda on, log: offer.update(on=on) or line
        with mock.patch.object(gui.App, "gamemode_offer", staticmethod(lambda: dict(offer))):
            a = gui.App()
            try:
                self.assertIsNotNone(a.gamemode_sw)
                s = a.setup
                self.assertEqual(s.find_withtag("gmbox"), ())          # not on step 1
                self.wait(a, s.ready)
                s.press("Skip")
                self.wait(a, lambda: s.step == 2 and s.ready())
                self.assertTrue(s.find_withtag("gmbox"))
                self.assertEqual(s.itemcget("gmtick", "state"), "hidden")
                with mock.patch.object(cli, "set_gamemode", side_effect=setter("LINE-ON")) as called:
                    s.toggle_gamemode()
                called.assert_called_once()
                self.assertTrue(called.call_args[0][0])
                self.assertEqual(s.itemcget("gmtick", "state"), "normal")
                self.assertTrue(a.gamemode)                           # the main window's switch follows
                with mock.patch.object(setup_screen.osdep, "open_external"):
                    s.press("Open Steam properties")
                self.wait(a, lambda: s.opened and s.ready())
                self.assertEqual(s.itemcget("gmtick", "state"), "normal")     # still on after the rebuild
                with mock.patch.object(cli, "set_gamemode", side_effect=setter("LINE-OFF")):
                    s.toggle_gamemode()
                self.assertEqual(a.clipboard_get(), "LINE-OFF")
                self.assertIn("GameMode off", s.itemcget("message", "text"))
                with mock.patch.object(cli, "set_gamemode", side_effect=setter("LINE-MAIN")):
                    self.assertEqual(a.toggle_gamemode(), "LINE-MAIN")
                self.assertEqual(a.clipboard_get(), "LINE-MAIN")
            finally:
                a.destroy()

    def test_no_gamemode_controls_when_not_offered(self):
        from unittest import mock
        from sgmm import gui
        with mock.patch.object(gui.App, "gamemode_offer", staticmethod(lambda: {"offered": False, "on": False})):
            a = gui.App()
            try:
                self.assertIsNone(a.gamemode_sw)
                self.wait(a, a.setup.ready)
                a.setup.press("Skip")
                self.wait(a, lambda: a.setup.step == 2 and a.setup.ready())
                self.assertEqual(a.setup.find_withtag("gmbox"), ())
            finally:
                a.destroy()


class ContainerMods(unittest.TestCase):
    """The `container` op ships finished IoStore .utoc/.ucas/.pak triplets (built with retoc) that deploy as siblings
    in the game's Paks folder, not into the composed pak. See sg2-skins."""

    def setUp(self):
        self.game = tempfile.mkdtemp()
        self.paks = os.path.join(self.game, "PortalWars", "Content", "Paks")
        os.makedirs(self.paks)
        open(os.path.join(self.paks, "pakchunk0-WindowsNoEditor.pak"), "wb").write(b"game")

    def _mod(self, mid, names):
        d = tempfile.mkdtemp()
        cdir = os.path.join(d, "containers")
        os.makedirs(cdir)
        for n in names:
            open(os.path.join(cdir, n), "wb").write(("data of " + n).encode())
        json.dump({"schema": 1, "id": mid, "name": mid, "version": "1",
                   "ops": [{"op": "container", "from": "containers"}]}, open(os.path.join(d, "mod.json"), "w"))
        return d

    def _state(self):
        s = state.load()
        s.update(installed={}, enabled=[], priority={}, options={}, deployed={}, scripts=[])
        return s

    def test_deploy_then_remove(self):
        from unittest import mock
        names = ["pakchunk100-SGMM-x_P.utoc", "pakchunk100-SGMM-x_P.ucas", "pakchunk100-SGMM-x_P.pak"]
        s = self._state()
        catalog.install_folder(self._mod("skin", names), s)
        s["enabled"] = ["skin"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            compose.apply(self.game, s, {}, lambda m: None)
        for n in names:
            self.assertTrue(os.path.exists(os.path.join(self.paks, n)), n)
        self.assertEqual(set(s["deployed"]["containers"]), set(names))
        self.assertFalse(os.path.exists(os.path.join(self.paks, compose.PAK_NAME)))   # container-only: no composed pak
        # disabling removes exactly our files, leaves the real game pak
        s["enabled"] = []
        compose.apply(self.game, s, {}, lambda m: None)
        for n in names:
            self.assertFalse(os.path.exists(os.path.join(self.paks, n)), n)
        self.assertTrue(os.path.exists(os.path.join(self.paks, "pakchunk0-WindowsNoEditor.pak")))
        self.assertEqual(s["deployed"], {})

    def test_container_mod_needs_the_patch(self):
        from unittest import mock
        s = self._state()
        catalog.install_folder(self._mod("skin", ["pakchunk100-SGMM-x_P.utoc"]), s)
        s["enabled"] = ["skin"]
        with mock.patch.object(exepatch, "state", return_value="unpatched"):
            with self.assertRaises(compose.ComposeError) as cm:
                compose.apply(self.game, s, {}, lambda m: None)
        self.assertIn("patch", str(cm.exception))

    def test_two_mods_sharing_a_filename_conflict(self):
        from unittest import mock
        s = self._state()
        catalog.install_folder(self._mod("a", ["pakchunk100-SGMM-x_P.utoc"]), s)
        catalog.install_folder(self._mod("b", ["pakchunk100-SGMM-x_P.utoc"]), s)
        s["enabled"] = ["a", "b"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            with self.assertRaises(compose.ComposeError) as cm:
                compose.apply(self.game, s, {}, lambda m: None)
        self.assertIn("both ship", str(cm.exception))

    def test_refuses_to_overwrite_a_foreign_file(self):
        from unittest import mock
        open(os.path.join(self.paks, "pakchunk100-SGMM-x_P.utoc"), "wb").write(b"not ours")
        s = self._state()
        catalog.install_folder(self._mod("skin", ["pakchunk100-SGMM-x_P.utoc"]), s)
        s["enabled"] = ["skin"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            with self.assertRaises(compose.ComposeError) as cm:
                compose.apply(self.game, s, {}, lambda m: None)
        self.assertIn("already in the game", str(cm.exception))
        self.assertEqual(open(os.path.join(self.paks, "pakchunk100-SGMM-x_P.utoc"), "rb").read(), b"not ours")

    @staticmethod
    def _utoc(assets, hashes=None):
        """A minimal valid .utoc whose directory index lists `assets`. With `hashes` (one 20-byte value per asset) it
        also has one chunk entry per asset and the chunk metadata after the index, as retoc writes them."""
        def fs(t):
            return struct.pack("<i", len(t) + 1) + t.encode() + b"\0"
        names = list(assets)
        blob = fs("../../../") + struct.pack("<I", 1) + struct.pack("<4I", 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0 if names else 0xFFFFFFFF)
        blob += struct.pack("<I", len(names))
        for i in range(len(names)):
            blob += struct.pack("<3I", i, i + 1 if i + 1 < len(names) else 0xFFFFFFFF, i if hashes else 0)
        blob += struct.pack("<I", len(names)) + b"".join(fs(n) for n in names)
        head = bytearray(0x90)
        head[:16] = b"-==--==--==--==-"
        head[0x10] = 3
        struct.pack_into("<I", head, 0x14, 0x90)       # header size; no blocks or methods follow
        struct.pack_into("<I", head, 0x30, len(blob))
        if not hashes:
            return bytes(head) + blob
        struct.pack_into("<I", head, 0x18, len(names))
        entries = b"\0" * (22 * len(names))           # chunk ids (12) + offset/length (10): unused here
        metas = b"".join(h + b"\0" * 13 for h in hashes)
        return bytes(head) + entries + blob + metas

    def _utoc_mod(self, mid, assets, hashes=None):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "containers"))
        open(os.path.join(d, "containers", "pakchunk100-SGMM-%s_P.utoc" % mid), "wb").write(self._utoc(assets, hashes))
        json.dump({"schema": 1, "id": mid, "name": mid, "version": "1",
                   "ops": [{"op": "container", "from": "containers"}]}, open(os.path.join(d, "mod.json"), "w"))
        return d

    def test_reads_the_asset_list(self):
        from sgmm import iostore
        d = self._utoc_mod("x", ["PortalWars/Content/A/B.uasset", "PortalWars/Content/A/B.uexp"])
        listed = iostore.assets(os.path.join(d, "containers", "pakchunk100-SGMM-x_P.utoc"))
        self.assertEqual(listed, ["../../../PortalWars/Content/A/B.uasset", "../../../PortalWars/Content/A/B.uexp"])
        with self.assertRaises(ValueError):
            iostore.assets(os.path.join(d, "mod.json"))

    def test_two_mods_overriding_one_asset_conflict(self):
        from unittest import mock
        s = self._state()
        catalog.install_folder(self._utoc_mod("a", ["PortalWars/Content/A/Mesh.uasset", "PortalWars/Content/A/OnlyA.uasset"]), s)
        catalog.install_folder(self._utoc_mod("b", ["PortalWars/Content/a/mesh.uasset"]), s)
        s["enabled"] = ["a", "b"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            with self.assertRaises(compose.ComposeError) as cm:
                compose.apply(self.game, s, {}, lambda m: None)
        self.assertIn("both replace the game asset", str(cm.exception))
        self.assertIn("content/a/mesh.uasset", str(cm.exception).lower())

    def test_identical_copies_of_one_asset_stack(self):
        """Character containers all carry the base game's skeletons unmodified: same chunk hash, no conflict."""
        from unittest import mock
        from sgmm import iostore
        skel, same, other = "PortalWars/Content/S/Skeleton.uasset", b"\x11" * 20, b"\x22" * 20
        da = self._utoc_mod("a", [skel, "PortalWars/Content/A/Mesh.uasset"], [same, other])
        self.assertEqual(iostore.asset_hashes(os.path.join(da, "containers", "pakchunk100-SGMM-a_P.utoc")),
                         {"../../../" + skel: same.hex(), "../../../PortalWars/Content/A/Mesh.uasset": other.hex()})
        s = self._state()
        catalog.install_folder(da, s)
        catalog.install_folder(self._utoc_mod("b", [skel, "PortalWars/Content/B/Mesh.uasset"], [same, other]), s)
        s["enabled"] = ["a", "b"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            compose.apply(self.game, s, {}, lambda m: None)
        self.assertEqual(len(s["deployed"]["containers"]), 2)

    def test_different_copies_of_one_asset_conflict(self):
        from unittest import mock
        skel = "PortalWars/Content/S/Skeleton.uasset"
        s = self._state()
        catalog.install_folder(self._utoc_mod("a", [skel], [b"\x11" * 20]), s)
        catalog.install_folder(self._utoc_mod("b", [skel], [b"\x33" * 20]), s)
        s["enabled"] = ["a", "b"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            with self.assertRaises(compose.ComposeError) as cm:
                compose.apply(self.game, s, {}, lambda m: None)
        self.assertIn("both replace the game asset", str(cm.exception))

    def test_different_assets_stack(self):
        from unittest import mock
        s = self._state()
        catalog.install_folder(self._utoc_mod("a", ["PortalWars/Content/A/One.uasset"]), s)
        catalog.install_folder(self._utoc_mod("b", ["PortalWars/Content/A/Two.uasset"]), s)
        s["enabled"] = ["a", "b"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            compose.apply(self.game, s, {}, lambda m: None)
        self.assertEqual(len(s["deployed"]["containers"]), 2)

    def test_container_alongside_an_audio_mod(self):
        from unittest import mock
        s = self._state()
        catalog.install_folder(self._mod("skin", ["pakchunk100-SGMM-x_P.utoc", "pakchunk100-SGMM-x_P.ucas"]), s)
        # an overlay mod so a composed pak is also produced
        od = tempfile.mkdtemp()
        os.makedirs(os.path.join(od, "overlay", "PortalWars"))
        open(os.path.join(od, "overlay", "PortalWars", "a.txt"), "w").write("x")
        json.dump({"schema": 1, "id": "aud", "name": "aud", "version": "1",
                   "ops": [{"op": "overlay", "from": "overlay"}]}, open(os.path.join(od, "mod.json"), "w"))
        catalog.install_folder(od, s)
        s["enabled"] = ["skin", "aud"]
        with mock.patch.object(exepatch, "state", return_value="patched"):
            compose.apply(self.game, s, {}, lambda m: None)
        self.assertTrue(os.path.exists(os.path.join(self.paks, compose.PAK_NAME)))                 # pak from overlay
        self.assertTrue(os.path.exists(os.path.join(self.paks, "pakchunk100-SGMM-x_P.utoc")))      # container
        self.assertEqual(set(s["deployed"]["containers"]), {"pakchunk100-SGMM-x_P.utoc", "pakchunk100-SGMM-x_P.ucas"})
        self.assertTrue(s["deployed"]["pak"])


class MovieMods(unittest.TestCase):
    """The `movie` op adds a mod's .mp4 beside the game's movies and points the startup movie list at it."""

    INI = b"[/Script/CommonStartupMoviePlayer.MoviePlayerSettings]\r\nbMoviesAreSkippable=True\r\n+StartupMovies=1047Games\r\n"

    def setUp(self):
        self.game = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.game, "PortalWars", "Content", "Paks"))
        self.movies = compose.movies_dir(self.game)
        os.makedirs(self.movies)
        open(os.path.join(self.game, "PortalWars", "Content", "Paks", "pakchunk0-WindowsNoEditor.pak"), "wb").write(b"game")
        open(os.path.join(self.movies, "1047Games.mp4"), "wb").write(b"original")
        self.ini = os.path.join(tempfile.mkdtemp(), "DefaultGame.ini")
        open(self.ini, "wb").write(self.INI)
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={}, deployed={}, scripts=[])

    def _mod(self, mid, replaces="1047Games", slot=None):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "movies"))
        open(os.path.join(d, "movies", "intro.mp4"), "wb").write(("movie of " + mid).encode())
        op = {"op": "movie", "replaces": replaces, "file": "movies/intro.mp4"}
        if slot:
            op["slot"] = slot
        json.dump({"schema": 1, "id": mid, "name": mid, "version": "1", "ops": [op]},
                  open(os.path.join(d, "mod.json"), "w"))
        catalog.install_folder(d, self.s)
        self.s["enabled"].append(mid) if mid not in self.s["enabled"] else None

    def _apply(self, patched="patched"):
        from unittest import mock
        with mock.patch.object(exepatch, "state", return_value=patched), \
                mock.patch.object(paks, "ensure_base", return_value={compose.GAME_INI: self.ini}):
            return compose.apply(self.game, self.s, {}, lambda m: None)

    def test_deploy_then_remove_leaves_the_original(self):
        self._mod("halo")
        self.assertEqual(self._apply()["movies"], ["SGMM_halo_1047Games.mp4"])
        added = os.path.join(self.movies, "SGMM_halo_1047Games.mp4")
        self.assertEqual(open(added, "rb").read(), b"movie of halo")
        self.assertTrue(os.path.exists(os.path.join(self.game, "PortalWars", "Content", "Paks", compose.PAK_NAME)))
        self._apply()                                   # applying again replaces our own file without complaint
        self.s["enabled"] = []
        self._apply()
        self.assertEqual(os.listdir(self.movies), ["1047Games.mp4"])
        self.assertEqual(open(os.path.join(self.movies, "1047Games.mp4"), "rb").read(), b"original")

    def test_only_the_movie_line_changes(self):
        out = compose._swap_movie(self.INI, "halo", "1047Games", "SGMM_halo_1047Games")
        self.assertEqual(out, self.INI.replace(b"=1047Games", b"=SGMM_halo_1047Games"))
        with self.assertRaises(compose.ComposeError):
            compose._swap_movie(self.INI, "halo", "Nope", "x")

    def test_slot_lets_priority_decide_otherwise_conflict(self):
        self._mod("a")
        self._mod("b")
        with self.assertRaises(compose.ComposeError):
            self._apply()
        self.s.update(installed={}, enabled=[], priority={})
        self._mod("a", slot="movie.intro")
        self._mod("b", slot="movie.intro")
        self.assertEqual(len(self._apply()["movies"]), 1)

    def test_needs_the_patch_and_never_overwrites_a_foreign_file(self):
        self._mod("halo")
        with self.assertRaises(compose.ComposeError):
            self._apply("unpatched")
        open(os.path.join(self.movies, "SGMM_halo_1047Games.mp4"), "wb").write(b"not ours")
        with self.assertRaises(compose.ComposeError):
            self._apply()
        self.assertEqual(open(os.path.join(self.movies, "SGMM_halo_1047Games.mp4"), "rb").read(), b"not ours")


def paths_stage():
    from sgmm import paths
    return os.path.join(paths.sub("build"), "stage")


def tearDownModule():
    shutil.rmtree(os.environ["SGMM_HOME"], ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
