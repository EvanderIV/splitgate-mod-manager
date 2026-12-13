"""Asset registry reader/writer (sgmm/assetregistry.py). The real-game checks need SGMM_REAL_GAME=<Splitgate folder>."""
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from sgmm import assetregistry as A  # noqa: E402

# (name, hash) pairs read from the game's own registry: one per code path of CityHash64 (length 1, 4-7, 8-16, 17-32, 33-64, >64)
HASH_VECTORS = [
    ("H", 15861341763280603057), ("L", 12515608275629767921),
    ("Abyss_C", 12222342972474559066), ("World", 16436542438370751598),
    ("/Game/Maps", 15756284783577604072), ("Atlantis_C", 10195271710140199754),
    ("MapBuildDataRegistry", 6854753642957084614), ("/Game/Maps/Atlantis", 12568914776605402732),
    ("/Game/Maps/Forge_Island.Forge_Island", 13498439433472777391),
    ("/Game/Maps/Decay_Blockout_WIP_BuiltData.Decay_Blockout_WIP_BuiltData", 8596294438878147559),
    ("/Game/Maps/Foregone_Destruction_BuiltData.Foregone_Destruction_BuiltData", 10125602197628540436),
]


def tiny_registry():
    """A hand-made registry with one skin-like asset: just enough of the real layout to exercise parse / clone / write."""
    r = A.Registry()
    r.header = A.VERSION_GUID + struct.pack("<i", 8)
    r.store_magic = A.BEGIN_MAGIC
    for n in ("None", "PrimaryAssetType", "PrimaryAssetName", "Armor", "Character_X_Base", "CustomizationCategory", "DisplayName", "CharacterSkinDataAsset",
              "/Game/X", "/Game/X/Character_X_Base", "Character_X_Base_obj", "/Game/X/Character_X_Base.Character_X_Base"):
        r.add_name(n)
    r.numberless_names += [r.name_index["Armor"], r.name_index["Character_X_Base"]]
    r.texts.append('LOCTABLE("/Game/T.T", "Base")')
    cat = r.add_ansi("ArmorCategory:CharacterCategory_X")
    pairs = [("PrimaryAssetType", (0 << 3) | A.V_NUMBERLESS_NAME), ("PrimaryAssetName", (1 << 3) | A.V_NUMBERLESS_NAME),
             ("CustomizationCategory", cat), ("DisplayName", (0 << 3) | A.V_TEXT)]
    begin = len(r.numberless_pairs)
    for k, v in pairs:
        r.numberless_pairs.append((r.name_index[k], v))
    a = A.Asset()
    a.object_path, a.package_path = r.fname("/Game/X/Character_X_Base.Character_X_Base"), r.fname("/Game/X")
    a.asset_class, a.package_name, a.asset_name = r.fname("CharacterSkinDataAsset"), r.fname("/Game/X/Character_X_Base"), r.fname("Character_X_Base_obj")
    a.map_handle = (1 << 63) | (len(pairs) << 32) | begin
    a.bundles, a.chunk_ids, a.package_flags = [], [16], 0
    r.assets.append(a)
    r.dep_section = struct.pack("<qi", 4, 0)
    return r


class CityHash(unittest.TestCase):
    def test_vectors_from_the_game(self):
        for name, h in HASH_VECTORS:
            self.assertEqual(A.name_hash(name), h, name)

    def test_case_is_ignored(self):
        self.assertEqual(A.name_hash("/Game/Maps/Forge_Island"), A.name_hash("/game/maps/FORGE_island"))


class Tiny(unittest.TestCase):
    def test_round_trip(self):
        data = tiny_registry().serialize()
        self.assertEqual(A.Registry.parse(data).serialize(), data)

    def test_tags_read_back(self):
        r = A.Registry.parse(tiny_registry().serialize())
        tags = dict(r.tags_of(r.assets[0]))
        self.assertEqual(tags["PrimaryAssetType"], "Armor")
        self.assertEqual(tags["PrimaryAssetName"], "Character_X_Base")
        self.assertEqual(tags["CustomizationCategory"], "ArmorCategory:CharacterCategory_X")

    def test_clone_replaces_values_and_keeps_the_original(self):
        r = A.Registry.parse(tiny_registry().serialize())
        before = r.tags_of(r.assets[0])
        r.clone_asset("/Game/X/Character_X_Base", "/Game/Uma/Skins/M/Character_Uma_M", "Character_Uma_M",
                      {"PrimaryAssetName": "Character_Uma_M", "CustomizationCategory": "ArmorCategory:CharacterCategory_Uma", "DisplayName": A.invtext('Mi"hono')})
        r2 = A.Registry.parse(r.serialize())
        self.assertEqual(r2.tags_of(r2.assets[0]), before)
        new = r2.find("/Game/Uma/Skins/M/Character_Uma_M")
        tags = dict(r2.tags_of(new))
        self.assertEqual(tags["PrimaryAssetName"], "Character_Uma_M")
        self.assertEqual(tags["PrimaryAssetType"], "Armor")
        self.assertEqual(tags["CustomizationCategory"], "ArmorCategory:CharacterCategory_Uma")
        self.assertEqual(tags["DisplayName"], 'INVTEXT("Mi\\"hono")')
        self.assertEqual(r2.text_of(new.package_path), "/Game/Uma/Skins/M")
        self.assertEqual(r2.text_of(new.asset_class), "CharacterSkinDataAsset")
        self.assertEqual(new.chunk_ids, [16])
        self.assertEqual(r2.serialize(), r.serialize())
        for n, h in zip(r2.names, r2.hashes):
            self.assertEqual(A.name_hash(n), h)

    def test_clone_errors_are_loud(self):
        r = A.Registry.parse(tiny_registry().serialize())
        with self.assertRaises(A.RegistryError):
            r.clone_asset("/Game/Nope", "/Game/Y/Z", "Z")
        with self.assertRaises(A.RegistryError):
            r.clone_asset("/Game/X/Character_X_Base", "/Game/Y/Z", "Z", {"NoSuchTag": "1"})

    def test_rejects_other_formats(self):
        with self.assertRaises(A.RegistryError):
            A.Registry.parse(b"\0" * 64)
        data = bytearray(tiny_registry().serialize())
        data[16:20] = struct.pack("<i", 17)
        with self.assertRaises(A.RegistryError):
            A.Registry.parse(bytes(data))


class RegistryOp(unittest.TestCase):
    """The `registry` op (compose.py): mods add entries to the player's own registry; nothing of the game is shipped."""

    SKINBP = "/Game/X/SkinBP_X.SkinBP_X_C"

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("SGMM_HOME", tempfile.mkdtemp(prefix="sgmm_regop_"))

    def setUp(self):
        from sgmm import state
        r = tiny_registry()
        a = r.assets[0]
        a.chunk_ids = [16, 17]
        a.bundles = [(r.fname("Inventory"), [(r.fname(self.SKINBP), "")])]
        self.base = tempfile.mkdtemp()
        self.reg_path = os.path.join(self.base, "AssetRegistry.bin")
        open(self.reg_path, "wb").write(r.serialize())
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={})

    def entry(self, code="M", **extra):
        e = {"clone": "/Game/X/Character_X_Base", "package": "/Game/%s/Character_%s_Base" % (code, code),
             "asset": "Character_%s_Base" % code, "tags": {"PrimaryAssetName": "Character_%s_Base" % code},
             "display_name": "Mihono Bourbon", "bundles": {self.SKINBP: "/Game/%s/SkinBP_%s.SkinBP_%s_C" % (code, code, code)}}
        e.update(extra)
        return e

    def mod(self, mid, entries, cosmetics=None):
        import json
        from sgmm import catalog, state
        d = tempfile.mkdtemp()
        man = {"schema": 1, "id": mid, "name": mid, "version": "1.0.0", "ops": [{"op": "registry", "assets": entries}]}
        if cosmetics:
            man["cosmetics"] = cosmetics
        json.dump(man, open(os.path.join(d, "mod.json"), "w"))
        catalog.install_folder(d, self.s)
        self.s["priority"][mid] = state.next_priority(self.s)
        self.s["enabled"].append(mid)

    def compose(self):
        from sgmm import compose, paths
        compose.compose(None, self.s, {}, lambda m: None, rotate=False,
                        base_provider=lambda rels: {r: self.reg_path for r in rels})
        out = os.path.join(paths.sub("build"), "stage", "PortalWars", "AssetRegistry.bin")
        return A.Registry.parse(open(out, "rb").read())

    def test_adds_the_entry_to_the_players_registry(self):
        self.mod("skin", [self.entry()])
        r = self.compose()
        self.assertIsNotNone(r.find("/Game/X/Character_X_Base"))                  # the original stays
        new = r.find("/Game/M/Character_M_Base")
        tags = dict(r.tags_of(new))
        self.assertEqual(tags["PrimaryAssetName"], "Character_M_Base")
        self.assertEqual(tags["DisplayName"], 'INVTEXT("Mihono Bourbon")')
        self.assertEqual(new.chunk_ids, [16])                                      # first chunk id only
        self.assertEqual([r.text_of(f) for f, _s in new.bundles[0][1]], ["/Game/M/SkinBP_M.SkinBP_M_C"])

    def test_two_skin_mods_stack(self):
        self.mod("a", [self.entry("M")])
        self.mod("b", [self.entry("N")])
        r = self.compose()
        self.assertIsNotNone(r.find("/Game/M/Character_M_Base"))
        self.assertIsNotNone(r.find("/Game/N/Character_N_Base"))

    def test_conflicts_and_bad_entries_are_refused(self):
        from sgmm import compose
        cases = [
            [[self.entry()], [self.entry()]],                                              # two mods, one package
            [[self.entry(package="/Game/../Engine/Evil")]],                                # not a plain path
            [[self.entry(clone="/Game/Nope/Missing")]],                                    # no such template
            [[self.entry(bundles={"/Game/X/Other.Other_C": "/Game/M/SkinBP_M.SkinBP_M_C"})]],   # rename never used
            [[self.entry(tags={"NoSuchTag": "x"})]],
            [[self.entry(package="/Game/X/Character_X_Base")]],                           # already registered
        ]
        for i, mods in enumerate(cases):
            self.setUp()
            for j, entries in enumerate(mods):
                self.mod("m%d" % j, entries)
            with self.assertRaises(compose.ComposeError, msg="case %d" % i):
                self.compose()

    def test_modlist_lists_cosmetics_with_their_fingerprint(self):
        from sgmm import scripts
        self.mod("skin", [self.entry()], cosmetics=[{"id": "Character_M_Base", "fallback": "Character_T200_Base",
                                                     "name": "Mihono Bourbon"}])
        lines = [l.split("\t") for l in scripts.modlist_text(self.s, "skin").splitlines() if l.startswith("cosmetic\t")]
        self.assertEqual(lines, [["cosmetic", "skin", "1.0.0", "-", "Character_M_Base", "Character_T200_Base",
                                  "Mihono Bourbon"]])
        self.setUp()
        self.mod("bad", [self.entry()], cosmetics=[{"id": "Character M;rm", "fallback": "Character_T200_Base"}])
        with self.assertRaises(ValueError):
            scripts.modlist_text(self.s, "bad")


def _fs(s):
    raw = s.encode("ascii") + b"\0"
    return struct.pack("<i", len(raw)) + raw


def _tag(name, typ, value, extra=b""):
    return _fs(name) + _fs(typ) + struct.pack("<ii", len(value), 0) + extra + b"\0" + value


def fake_save(armor="Character_T200_Gold"):
    """A GVAS save laid out like the game's (savegame.py docstring): header, one property before, the equipped list
    (a weapon entry and the character entry), one property after, None, trailing zeros."""
    def entry(kind, value):
        return (_tag("SlotNum", "IntProperty", struct.pack("<i", -1))
                + _tag("CustomizationType", "EnumProperty", _fs("ECustomizationType::" + kind), _fs("ECustomizationType"))
                + _tag("CustomizationValue", "StrProperty", _fs(value)) + _fs("None"))
    elems = entry("Shotgun", "Shotgun_Base") + entry("Armor", armor)
    inner = _fs("EquippedCustomizations") + _fs("StructProperty") + struct.pack("<ii", len(elems), 0) \
        + _fs("EquippedCustomization") + b"\0" * 16 + b"\0"
    arr = _tag("EquippedCustomizations", "ArrayProperty", struct.pack("<i", 2) + inner + elems, _fs("StructProperty"))
    st = _tag("EquippedCustomizations", "StructProperty", arr + _fs("None"), _fs("EquippedCustomizations") + b"\0" * 16)
    head = b"GVAS" + struct.pack("<ii", 2, 522) + struct.pack("<HHHI", 4, 27, 2, 0) + _fs("++UE4+Release-4.27") \
        + struct.pack("<ii", 3, 1) + b"\x11" * 16 + struct.pack("<i", 7) + _fs("/Script/PortalWars.PortalWarsSaveGame")
    return (head + _tag("Level", "IntProperty", struct.pack("<i", 9)) + st
            + _tag("Name", "StrProperty", _fs("x")) + _fs("None") + b"\0" * 4)


class SaveRepair(unittest.TestCase):
    """savegame.py: the equipped character goes back to a base-game skin when its mod is off (Evan, 2026-12-08)."""

    def setUp(self):
        from sgmm import state
        os.environ["SGMM_HOME"] = tempfile.mkdtemp(prefix="sgmm_save_")
        self.saves = tempfile.mkdtemp()
        os.environ["SGMM_SAVE_DIR"] = self.saves
        self.path = os.path.join(self.saves, "123.sav")
        self.s = state.load()
        self.s.update(installed={}, enabled=[], priority={}, options={})

    def tearDown(self):
        os.environ.pop("SGMM_SAVE_DIR", None)

    def skin_mod(self, enabled=True):
        import json
        from sgmm import catalog, state
        d = tempfile.mkdtemp()
        json.dump({"schema": 1, "id": "skin", "name": "skin", "version": "1.0.0", "ops": [],
                   "cosmetics": [{"id": "Character_MIHO_Base", "fallback": "Character_T200_Base"}]},
                  open(os.path.join(d, "mod.json"), "w"))
        catalog.install_folder(d, self.s)
        self.s["priority"]["skin"] = state.next_priority(self.s)
        if enabled:
            self.s["enabled"].append("skin")

    def armor(self):
        from sgmm import savegame
        return savegame.armor(open(self.path, "rb").read())

    def test_reads_and_changes_only_the_character(self):
        from sgmm import savegame
        b = fake_save()
        self.assertEqual(savegame.armor(b), "Character_T200_Gold")
        out = savegame.set_armor(b, "Character_MIHO_Base_Longer_Name")
        self.assertEqual([v for _k, v, _i in savegame.equipped(out)], ["Shotgun_Base", "Character_MIHO_Base_Longer_Name"])
        self.assertEqual(savegame.set_armor(out, "Character_T200_Gold"), b)            # back to the same bytes

    def test_remembers_vanilla_and_puts_it_back_when_the_mod_is_off(self):
        from sgmm import savegame
        self.skin_mod()
        open(self.path, "wb").write(fake_save("Character_T200_Gold"))
        savegame.repair(None, self.s, lambda m: None)                                  # remembered
        open(self.path, "wb").write(fake_save("Character_MIHO_Base"))                 # player picks the mod's skin
        self.assertEqual(savegame.repair(None, self.s, lambda m: None), [])             # mod on: untouched
        self.s["enabled"].remove("skin")
        changed = savegame.repair(None, self.s, lambda m: None)
        self.assertEqual(changed, [("123.sav", "Character_MIHO_Base", "Character_T200_Gold")])
        self.assertEqual(self.armor(), "Character_T200_Gold")
        backups = os.listdir(os.path.join(os.environ["SGMM_HOME"], "save-backups"))
        self.assertEqual(len(backups), 1)

    def test_uses_the_fallback_without_memory_and_after_uninstall(self):
        from sgmm import savegame
        self.skin_mod(enabled=False)
        open(self.path, "wb").write(fake_save("Character_MIHO_Base"))
        savegame.repair(None, self.s, lambda m: None)
        self.assertEqual(self.armor(), "Character_T200_Base")
        # the mod's ids stay known after it is uninstalled
        open(self.path, "wb").write(fake_save("Character_MIHO_Base"))
        self.s["installed"].clear()
        savegame.repair(None, self.s, lambda m: None)
        self.assertEqual(self.armor(), "Character_T200_Base")

    def test_a_save_it_cannot_read_is_left_alone(self):
        from sgmm import savegame
        self.skin_mod(enabled=False)
        junk = fake_save("Character_MIHO_Base")[:200]
        open(self.path, "wb").write(junk)
        logs = []
        savegame.repair(None, self.s, logs.append)
        self.assertEqual(open(self.path, "rb").read(), junk)
        self.assertTrue(any("could not check" in m for m in logs))

    def test_isolated_home_never_looks_at_real_saves(self):
        from sgmm import savegame
        os.environ.pop("SGMM_SAVE_DIR")
        self.assertEqual(savegame.save_files("C:/anything"), [])


@unittest.skipUnless(os.environ.get("SGMM_REAL_GAME"), "set SGMM_REAL_GAME=<Splitgate folder> to run")
class RealGame(unittest.TestCase):
    """Verified 2026-12-06 on the 4.27.2 game files: byte-identical round trip of the 28.9 MB file, and all 264,254 name hashes."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("SGMM_HOME", tempfile.mkdtemp(prefix="sgmm_areg_"))      # never touch the player's real cache
        from sgmm import paks
        cls.path = paks.ensure_base(os.environ["SGMM_REAL_GAME"], ["PortalWars/AssetRegistry.bin"])["PortalWars/AssetRegistry.bin"]
        with open(cls.path, "rb") as f:
            cls.data = f.read()
        cls.reg = A.Registry.parse(cls.data)

    def test_round_trip_is_byte_identical(self):
        self.assertEqual(self.reg.serialize(), self.data)

    def test_every_name_hash_matches(self):
        bad = [n for n, h in zip(self.reg.names, self.reg.hashes) if A.name_hash(n) != h]
        self.assertEqual(bad[:5], [])

    def test_a_t200_skin_and_category_are_there(self):
        skin = dict(self.reg.tags_of(self.reg.find("/Game/Characters/T200/Skins/Zenith/Character_T200_Zenith")))
        self.assertEqual((skin["PrimaryAssetType"], skin["PrimaryAssetName"]), ("Armor", "Character_T200_Zenith"))
        cat = dict(self.reg.tags_of(self.reg.find("/Game/Characters/T200/CharacterCategory_T200")))
        self.assertEqual(cat["PrimaryAssetType"], "ArmorCategory")

    def test_adding_a_character_changes_nothing_else(self):
        r = A.Registry.parse(self.data)
        n_assets = len(r.assets)
        r.clone_asset("/Game/Characters/T200/CharacterCategory_T200", "/Game/Characters/Umamusume/CharacterCategory_Umamusume", "CharacterCategory_Umamusume",
                      {"PrimaryAssetName": "CharacterCategory_Umamusume", "DefaultCustomizationId": "Armor:Character_Umamusume_Mihono"})
        r.clone_asset("/Game/Characters/T200/Skins/Zenith/Character_T200_Zenith", "/Game/Characters/Umamusume/Skins/Mihono/Character_Umamusume_Mihono",
                      "Character_Umamusume_Mihono", {"PrimaryAssetName": "Character_Umamusume_Mihono",
                                                     "CustomizationCategory": "ArmorCategory:CharacterCategory_Umamusume"})
        out = r.serialize()
        r2 = A.Registry.parse(out)
        self.assertEqual(len(r2.assets), n_assets + 2)
        self.assertEqual(r2.serialize(), out)
        base = A.Registry.parse(self.data)
        for x, y in zip(base.assets[::97], r2.assets[::97]):
            self.assertEqual(base.tags_of(x), r2.tags_of(y))
            self.assertEqual(base.text_of(x.package_name), r2.text_of(y.package_name))
        self.assertEqual(r2.dep_section, base.dep_section)


if __name__ == "__main__":
    unittest.main()
