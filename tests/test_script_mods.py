"""Script mods ("lua" op) and the Meridian install prompt:  python -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SGMM_HOME", tempfile.mkdtemp(prefix="sgmm_test_"))

from sgmm import catalog, compose, meridian, paths, scripts, session, state  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def mod_folder(mid, version="1.0.0", **extra):
    d = tempfile.mkdtemp()
    man = {"schema": 1, "id": mid, "name": mid.title(), "version": version, "ops": []}
    man.update(extra)
    write(os.path.join(d, "mod.json"), json.dumps(man))
    write(os.path.join(d, "lua", "Scripts", "main.lua"), "-- test")
    return d


def fresh_state():
    s = state.load()
    s.update(installed={}, enabled=[], priority={}, options={}, scripts=[], deployed={})
    state.save(s)
    return s


class ScriptMods(unittest.TestCase):
    def setUp(self):
        self.game = tempfile.mkdtemp()
        self.win64 = os.path.join(self.game, scripts.WIN64)
        os.makedirs(paths.paks_dir(self.game))
        os.makedirs(self.win64)
        self.s = fresh_state()
        self.add("meridian", side="server", ops=[{"op": "lua", "name": "Meridian", "modlist": True}],
                 options={"mode": {"type": "string", "default": "observe"}})
        self.dest = os.path.join(self.win64, "ue4ss", "Mods", "Meridian")
        self.logs = []
        scripts.remember_catalog({"mods": []})

    def add(self, mid, **extra):
        catalog.install_folder(mod_folder(mid, **extra), self.s)
        self.s["enabled"].append(mid)

    def ue4ss(self):
        write(os.path.join(self.win64, "ue4ss", "UE4SS.dll"), "x")

    def apply(self):
        return compose.apply(self.game, self.s, {}, self.logs.append)

    def test_when_ue4ss_cant_be_installed_nothing_is_written_and_the_player_is_told(self):
        write(os.path.join(self.win64, "dwmapi.dll"), "another proxy")          # not UE4SS: never replaced
        self.assertEqual(self.apply()["scripts"], [])
        self.assertEqual(os.listdir(self.win64), ["dwmapi.dll"])
        with open(os.path.join(self.win64, "dwmapi.dll"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "another proxy")
        self.assertTrue(any("won't replace it" in line for line in self.logs))
        self.assertTrue(any("UE4SS is not installed" in line for line in self.logs))
        self.assertEqual(compose.scripts_not_running(self.s, {"scripts": []}), ["meridian"])

    # ------------------------------------------------ UE4SS installed by the manager (ue4ss.py)
    def listing(self):
        out = []
        for dp, _dn, fn in os.walk(self.win64):
            out += [os.path.relpath(os.path.join(dp, f), self.win64).replace(os.sep, "/") for f in fn]
        return sorted(out)

    def test_ue4ss_comes_with_the_first_script_mod_and_goes_with_the_last(self):
        from sgmm import ue4ss
        self.assertEqual(self.apply()["scripts"], ["Meridian"])
        self.assertEqual(ue4ss.status(self.game, self.s), "ours")
        for rel in ue4ss.bundled_files():
            self.assertTrue(os.path.isfile(os.path.join(self.win64, *rel.split("/"))), rel)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "Scripts", "main.lua")))
        self.assertEqual(sorted(self.s["ue4ss"]["files"]), sorted(ue4ss.bundled_files()))
        self.assertFalse([f for f in self.listing() if f.endswith(".sgmm-tmp")])
        # UE4SS writes its log; switching the script mod off takes everything out again
        write(os.path.join(self.win64, "ue4ss", "UE4SS.log"), "log")
        self.s["enabled"].remove("meridian")
        self.apply()
        self.assertEqual(self.listing(), [])
        self.assertEqual(os.listdir(self.win64), [])
        self.assertNotIn("ue4ss", self.s)

    def test_a_ue4ss_the_player_installed_is_used_and_never_removed(self):
        from sgmm import ue4ss
        self.ue4ss()
        write(os.path.join(self.win64, "dwmapi.dll"), "theirs")
        self.assertEqual(self.apply()["scripts"], ["Meridian"])
        self.assertEqual(ue4ss.status(self.game, self.s), "theirs")
        self.assertNotIn("ue4ss", self.s)
        self.s["enabled"].remove("meridian")
        self.apply()
        self.assertEqual(self.listing(), ["dwmapi.dll", "ue4ss/UE4SS.dll"])

    def test_removal_keeps_a_settings_file_the_player_changed(self):
        self.apply()
        ini = os.path.join(self.win64, "ue4ss", "UE4SS-settings.ini")
        with open(ini, "a", encoding="utf-8") as f:
            f.write("\n; mine\n")
        self.s["enabled"].remove("meridian")
        self.apply()
        self.assertEqual(self.listing(), ["ue4ss/UE4SS-settings.ini"])
        self.assertTrue(any("kept files you changed: ue4ss/UE4SS-settings.ini" in line for line in self.logs))

    def test_uninstall_all_takes_ue4ss_out(self):
        from sgmm import cli
        self.apply()
        state.save(self.s)
        cfg = paths.load_config()
        self.addCleanup(paths.save_config, cfg)
        paths.save_config(dict(cfg, game_dir=self.game))
        with unittest.mock.patch.object(paths, "find_game", return_value=self.game):
            cli.do_uninstall_all(lambda m: None)
        self.assertEqual(self.listing(), [])
        self.assertNotIn("ue4ss", state.load())

    def test_missing_files_of_ours_are_put_back(self):
        self.apply()
        os.remove(os.path.join(self.win64, "ue4ss", "UE4SS_SDK_Backends", "UE4SS.json"))
        self.apply()
        self.assertTrue(os.path.isfile(os.path.join(self.win64, "ue4ss", "UE4SS_SDK_Backends", "UE4SS.json")))

    def test_the_bundle_is_the_tested_build_without_its_example_mods(self):
        from sgmm import ue4ss
        files = ue4ss.bundled_files()
        self.assertIn("dwmapi.dll", files)
        self.assertIn("ue4ss/UE4SS.dll", files)
        mods = {rel.split("/")[2] for rel in files if rel.startswith("ue4ss/Mods/") and rel.count("/") > 2}
        self.assertEqual(mods, {"shared"})                    # no cheat manager, console or keybind mods
        with open(files["ue4ss/UE4SS-settings.ini"], encoding="utf-8", errors="replace") as f:
            self.assertRegex(f.read(), r"(?m)^ConsoleEnabled\s*=\s*0")

    def test_deploy_writes_the_list_of_shared_mods_only(self):
        self.ue4ss()
        self.add("mode", side="both")
        self.add("music", side="client")
        self.add("plain")
        self.assertEqual(self.apply()["scripts"], ["Meridian"])
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "Scripts", "main.lua")))
        with open(os.path.join(self.dest, scripts.MODLIST), encoding="utf-8") as f:
            text = f.read()
        listed = [line.split("\t")[1] for line in text.splitlines() if line.startswith("mod\t")]
        self.assertEqual(listed, ["meridian", "mode"])
        self.assertIn("option\tmode\tobserve", text)

    def test_disabling_and_uninstalling_remove_only_our_folders(self):
        self.ue4ss()
        theirs = os.path.join(self.win64, "ue4ss", "Mods", "TheirMod", "x.lua")
        write(theirs, "x")
        self.apply()
        self.s["enabled"] = []
        self.apply()
        self.assertFalse(os.path.exists(self.dest))
        self.assertTrue(os.path.exists(theirs))
        self.s["enabled"] = ["meridian"]
        self.apply()
        compose.remove_deployed(self.game, self.s)
        self.assertFalse(os.path.exists(self.dest))
        self.assertEqual(self.s["scripts"], [])

    def test_a_folder_we_did_not_create_is_never_overwritten(self):
        self.ue4ss()
        write(os.path.join(self.dest, "mine.lua"), "x")
        self.assertEqual(self.apply()["scripts"], [])
        self.assertEqual(os.listdir(self.dest), ["mine.lua"])

    # ---- hot-load stubs (meridian/docs/RESTART_AND_HOTLOAD.md, tier 1)
    def mods(self, *parts):
        return os.path.join(self.win64, "ue4ss", "Mods", *parts)

    def marker(self, name):
        with open(self.mods(name, scripts.MARKER)) as f:
            return f.read().strip()

    def install_off(self, mid, name, **extra):
        catalog.install_folder(mod_folder(mid, ops=[{"op": "lua", "name": name}], **extra), self.s)

    def test_stubs_for_switched_off_and_catalog_script_mods(self):
        self.ue4ss()
        self.install_off("extra", "Extra")
        write(self.mods("Theirs", "main.lua"), "theirs")
        scripts.remember_catalog({"mods": [{"id": "remote", "scripts": ["Remote"]},
                                           {"id": "theirs", "scripts": ["Theirs"]},
                                           {"id": "bad", "scripts": ["..\\x"]}]})
        self.assertEqual(self.apply()["scripts"], ["Meridian"])        # stubs aren't "deployed" mods
        for name, mid in (("Extra", "extra"), ("Remote", "remote")):
            self.assertEqual(self.marker(name), "stub " + mid)
            with open(self.mods(name, "Scripts", "main.lua")) as f:
                self.assertTrue(f.read().startswith("--"))              # a comment: UE4SS registers, runs nothing
            self.assertFalse(os.path.exists(self.mods(name, "enabled.txt")))
        with open(self.mods("Theirs", "main.lua")) as f:
            self.assertEqual(f.read(), "theirs")                        # the player's own folder is left alone
        self.assertFalse(os.path.exists(self.mods("x")))
        self.s["enabled"] = []                                          # no Meridian: nothing would start them
        self.apply()
        self.assertEqual(sorted(os.listdir(self.mods())), ["Theirs"])

    def test_no_stubs_without_meridian_and_at_most_max(self):
        self.ue4ss()
        self.s["enabled"] = []
        self.add("plain", ops=[{"op": "lua", "name": "Plain"}])
        self.install_off("extra", "Extra")
        self.apply()
        self.assertEqual(os.listdir(self.mods()), ["Plain"])
        self.s["enabled"] = ["meridian"]
        scripts.remember_catalog({"mods": [{"id": "r%d" % i, "scripts": ["R%d" % i]} for i in range(5)]})
        old = scripts.MAX_STUBS
        scripts.MAX_STUBS = 2
        try:
            self.apply()
        finally:
            scripts.MAX_STUBS = old
        # installed ones first (Plain is switched off now, so it is a stub too); the catalog's R0-R4 didn't fit
        self.assertEqual(sorted(os.listdir(self.mods())), ["Extra", "Meridian", "Plain"])
        self.assertEqual(self.marker("Plain"), "stub plain")

    def step(self, mid):
        return {"id": mid, "name": mid, "version": "1.0.0", "size": 0, "record": None, "entry": None}

    def test_hot_load_fills_the_stub_and_updates_meridians_list(self):
        self.ue4ss()
        self.install_off("extra", "Extra", side="both")
        self.apply()
        state.save(self.s)
        steps = [self.step("extra")]
        meridian.start_session(steps, {}, self.logs.append, keep=False)
        self.assertEqual(meridian.hot_load(steps, self.game, self.logs.append), ["Extra"])
        with open(self.mods("Extra", "Scripts", "main.lua")) as f:
            self.assertEqual(f.read(), "-- test")                       # the real files
        self.assertEqual(self.marker("Extra"), "extra")                 # ours, no longer a stub
        with open(os.path.join(self.dest, scripts.MODLIST)) as f:
            text = f.read()
        self.assertIn("mod\textra\t1.0.0", text)                        # Meridian now answers hosts with it
        self.assertIn("\nsession\t", text)                              # ... and ends the session when it leaves
        self.assertEqual(state.load()["enabled"], ["meridian"])         # only for the session

        # the player leaves: the session ends, Extra becomes a stub again and Meridian is told to stop it
        request = os.path.join(tempfile.mkdtemp(), "r.txt")
        meridian.end_session(request, self.logs.append, game=self.game)
        with open(request + ".ended") as f:
            self.assertEqual(f.read(), "meridian-ended 1\nstop\tExtra\nend\n")
        self.assertEqual(self.marker("Extra"), "stub extra")
        with open(os.path.join(self.dest, scripts.MODLIST)) as f:
            text = f.read()
        self.assertNotIn("extra", text)
        self.assertNotIn("session", text)
        self.assertIsNone(state.load().get("session"))

    def test_ending_a_session_puts_the_players_own_copy_back(self):
        self.ue4ss()
        self.add("mine", ops=[{"op": "lua", "name": "Mine"}])           # the player's own, enabled, 1.0.0
        s = self.s
        lobby = mod_folder("mine", "2.0.0", ops=[{"op": "lua", "name": "Mine"}])
        write(os.path.join(lobby, "lua", "Scripts", "main.lua"), "-- lobby copy")
        s["session"] = {"started": 1, "keep": False, "folder": None, "on": [],
                        "mods": {"mine": {"version": "2.0.0", "dir": lobby, "name": "Mine"}}}
        with session.applied(s) as eff:                                 # the restart case: apply deploys it
            compose.apply(self.game, eff, {}, self.logs.append)
        state.save(s)
        with open(self.mods("Mine", "Scripts", "main.lua")) as f:
            self.assertEqual(f.read(), "-- lobby copy")
        request = os.path.join(tempfile.mkdtemp(), "r.txt")
        meridian.end_session(request, self.logs.append, game=self.game)
        with open(request + ".ended") as f:
            self.assertEqual(f.read(), "meridian-ended 1\nstop\tMine\nstart\tMine\nend\n")
        with open(self.mods("Mine", "Scripts", "main.lua")) as f:
            self.assertEqual(f.read(), "-- test")                       # the player's own 1.0.0 again
        self.assertEqual(state.load()["installed"]["mine"]["version"], "1.0.0")

    def test_hot_load_refuses_without_a_stub_or_with_pak_content(self):
        self.ue4ss()
        catalog.install_folder(mod_folder("audio", ops=[{"op": "lua", "name": "Audio"},
                                                        {"op": "overlay", "from": "x", "to": "y"}]), self.s)
        self.apply()
        state.save(self.s)
        meridian.start_session([self.step("audio")], {}, self.logs.append, keep=False)
        self.assertIsNone(meridian.hot_load([self.step("audio")], self.game, self.logs.append))
        self.assertEqual(self.marker("Audio"), "stub audio")            # untouched: the restart deploys it
        s = state.load()
        catalog.install_folder(mod_folder("late", ops=[{"op": "lua", "name": "Late"}]), s)
        state.save(s)                                                   # installed after the game started: no stub
        meridian.start_session([self.step("late")], {}, self.logs.append, keep=False)
        self.assertIsNone(meridian.hot_load([self.step("late")], self.game, self.logs.append))

    def test_install_hot_writes_ready_and_never_closes_the_game(self):
        ready = os.path.join(tempfile.mkdtemp(), "r.txt.ready")
        order = []

        def never(*a):
            order.append("restart path")
        result = meridian.restart_with([], {}, self.logs.append, close=never, prepare=never, deploy=never,
                                       apply=never, launch=never, hot=lambda: ["Lib", "Extra"], ready=ready)
        with open(ready) as f:
            self.assertEqual(f.read(), "meridian-ready 1\nhot\tLib\nhot\tExtra\nend\n")
        self.assertEqual((result, order), ("hot", []))
        result = meridian.restart_with([], {}, self.logs.append, close=lambda log: order.append("close"),
                                       prepare=lambda: None, deploy=lambda: None, apply=lambda: None,
                                       launch=lambda: order.append("launch"), hot=lambda: None, ready=ready + "2")
        self.assertEqual((result, order), ("restart", ["close", "launch"]))
        self.assertFalse(os.path.exists(ready + "2"))

    def test_unsafe_script_names_are_refused(self):
        self.ue4ss()
        for op in ({"op": "lua", "name": "..\\x"}, {"op": "lua", "name": "ok", "from": "../.."}):
            with self.assertRaises(ValueError):
                scripts.sync(self.game, self.s, [("m", tempfile.mkdtemp(), op)], self.logs.append)


class MeridianPrompt(unittest.TestCase):
    def setUp(self):
        self.s = fresh_state()
        self.dist = tempfile.mkdtemp()

    def entry(self, mid, version, older=(), **extra):
        def record(v):
            folder = mod_folder(mid, v, **extra)
            zpath = os.path.join(self.dist, "%s-%s.zip" % (mid, v))
            with zipfile.ZipFile(zpath, "w") as z:
                z.write(os.path.join(folder, "mod.json"), "mod.json")
            return dict({"version": v, "package": {"url": zpath, "sha256": catalog.sha256_file(zpath), "size": 1}},
                        **extra)
        out = dict(record(version), id=mid, name=mid.title())
        out["versions"] = [record(v) for v in older]
        return out

    def test_request_must_be_plain_ids_and_versions(self):
        self.assertEqual(meridian.parse_request("meridian-request 1\nmod\tmode\t1.0.0\n"), [("mode", "1.0.0")])
        for bad in ("", "mod\tmode\t1.0.0", "meridian-request 1\nmod\t../x\t1.0.0",
                    "meridian-request 1\nmod\thttp://x/y.zip\t1", "meridian-request 1\nmod\tm\t..\\..",
                    "meridian-request 1\nmod\tm\t1\textra"):
            with self.assertRaises(ValueError, msg=bad):
                meridian.parse_request(bad)

    def test_plan_picks_the_hosts_version_and_dependencies_first(self):
        remote = {"mode": self.entry("mode", "2.0.0", older=["1.0.0"], dependencies=["lib"]),
                  "lib": self.entry("lib", "1.0.0")}
        steps, problems = meridian.plan(self.s, remote, [("mode", "1.0.0")])
        self.assertEqual([(x["id"], x["version"]) for x in steps], [("lib", "1.0.0"), ("mode", "1.0.0")])
        self.assertEqual(problems, [])
        _steps, problems = meridian.plan(self.s, remote, [("mode", "3.0.0"), ("secret", "1.0.0")])
        self.assertEqual([p[0] for p in problems], ["mode", "secret"])

    def test_install_and_restart(self):
        remote = {"mode": self.entry("mode", "2.0.0", older=["1.0.0"])}
        steps, _ = meridian.plan(self.s, remote, [("mode", "1.0.0")])
        order = []
        meridian.restart_with(steps, {}, lambda m: None, close=lambda log: order.append("close"),
                              prepare=lambda: order.append("prepare"), deploy=lambda: order.append("deploy"),
                              apply=lambda: order.append("apply"), launch=lambda: order.append("launch"))
        s = state.load()
        # the slow part (compose) happens while the game still runs; after closing it only the copy is left
        self.assertEqual(order, ["prepare", "close", "deploy", "launch"])
        self.assertEqual((s["installed"], s["enabled"]), ({}, []))      # a lobby session, not an install
        m = s["session"]["mods"]["mode"]
        self.assertEqual(m["version"], "1.0.0")
        self.assertTrue(os.path.isfile(os.path.join(m["dir"], "mod.json")))
        self.assertTrue(m["held"])                                      # if kept: an update would break the match
        eff = session.effective(s)
        self.assertEqual((eff["enabled"], eff["installed"]["mode"]["version"]), (["mode"], "1.0.0"))

    def test_a_conflict_found_while_preparing_never_closes_the_game(self):
        steps, _ = meridian.plan(self.s, {"mode": self.entry("mode", "1.0.0")}, [("mode", "1.0.0")])
        order = []

        def prepare():
            order.append(("prepare", bool(state.load().get("session"))))
            raise RuntimeError("conflict")
        with self.assertRaises(RuntimeError):
            meridian.restart_with(steps, {}, lambda m: None, close=lambda log: order.append("close"),
                                  prepare=prepare, deploy=lambda: order.append("deploy"),
                                  apply=lambda: order.append("apply"), launch=lambda: order.append("launch"),
                                  keep=True)
        self.assertEqual(order, [("prepare", True)])                    # not closed, nothing deployed
        s = state.load()
        self.assertEqual((s.get("session"), s["installed"]), (None, {}))  # nothing kept after a failure
        self.assertEqual(os.listdir(paths.sub("sessions")), [])

    # ---- sessions (session.py)
    def own(self, mid, version="1.0.0", enabled=True):
        catalog.install_folder(mod_folder(mid, version), self.s)
        self.s["priority"][mid] = state.next_priority(self.s)
        if enabled:
            self.s["enabled"].append(mid)

    def session_with(self, keep=False, **mods):
        folder = paths.sub("sessions", "t")
        ses = {"started": 1000, "keep": keep, "folder": folder, "on": [], "mods": {}}
        for mid, version in mods.items():
            d = os.path.join(folder, mid)
            os.makedirs(d, exist_ok=True)
            write(os.path.join(d, "mod.json"), json.dumps({"schema": 1, "id": mid, "version": version, "ops": []}))
            ses["mods"][mid] = {"version": version, "dir": d, "name": mid}
        self.s["session"] = ses
        return ses

    def test_a_session_never_changes_the_players_own_lists(self):
        self.own("mine")
        self.own("other", enabled=False)
        self.own("lib", enabled=False)
        before = json.dumps([self.s["installed"], self.s["enabled"], self.s["priority"]], sort_keys=True)
        self.session_with(mine="2.0.0", new="1.0.0")["on"].append("lib")
        eff = session.effective(self.s)
        self.assertEqual(sorted(eff["enabled"]), ["lib", "mine", "new"])
        self.assertEqual(eff["installed"]["mine"]["version"], "2.0.0")  # the lobby's copy, for the session only
        top = max(self.s["priority"].values())
        self.assertTrue(all(eff["priority"][m] > top for m in ("lib", "mine", "new")))  # above the player's own
        with session.applied(self.s) as e:
            e["scripts"] = ["x"]                                        # what apply records comes back
        self.assertEqual(self.s["scripts"], ["x"])
        after = json.dumps([self.s["installed"], self.s["enabled"], self.s["priority"]], sort_keys=True)
        self.assertEqual(before, after)

    def test_ending_a_session_deletes_or_keeps_its_downloads(self):
        self.own("mine")
        ses = self.session_with(mine="2.0.0", new="1.0.0")
        session.end(self.s, lambda m: None)
        self.assertFalse(os.path.exists(ses["folder"]))
        self.assertEqual(sorted(self.s["installed"]), ["mine"])
        ses = self.session_with(keep=True, mine="2.0.0", new="1.0.0")
        session.end(self.s, lambda m: None)
        self.assertFalse(os.path.exists(ses["folder"]))
        self.assertEqual(self.s["installed"]["mine"]["version"], "1.0.0")   # the player's own copy is never replaced
        self.assertEqual(self.s["installed"]["new"]["version"], "1.0.0")    # kept ...
        self.assertTrue(os.path.isfile(os.path.join(self.s["installed"]["new"]["dir"], "mod.json")))
        self.assertEqual(self.s["enabled"], ["mine"])                       # ... switched off
        self.assertIsNone(self.s.get("session"))

    def test_a_session_ends_at_any_launch_but_meridians_restart_and_when_too_old(self):
        self.session_with(new="1.0.0")
        self.assertFalse(session.at_launch(self.s, True, lambda m: None))   # the restart carries it over
        self.assertFalse(session.expire(self.s, lambda m: None, now=lambda: 1000 + session.MAX_AGE - 1))
        self.assertTrue(self.s.get("session"))
        self.assertTrue(session.expire(self.s, lambda m: None, now=lambda: 1000 + session.MAX_AGE + 1))
        self.session_with(new="1.0.0")
        self.assertTrue(session.at_launch(self.s, False, lambda m: None))   # the player's own start, or a crash
        self.assertIsNone(self.s.get("session"))

    def test_a_failed_deploy_puts_the_enabled_mods_back(self):
        steps, _ = meridian.plan(self.s, {"mode": self.entry("mode", "1.0.0")}, [("mode", "1.0.0")])
        calls, launched = [], []

        def deploy():
            raise RuntimeError("locked")
        with self.assertRaises(RuntimeError):
            meridian.restart_with(steps, {}, lambda m: None, close=lambda log: None, prepare=lambda: None,
                                  deploy=deploy, apply=lambda: calls.append(state.load().get("session")),
                                  launch=lambda: launched.append(1))
        self.assertEqual(calls, [None])                                 # applied again without the session
        self.assertEqual(launched, [])

    def use_catalog(self, *entries):
        catalog_file = os.path.join(self.dist, "catalog.json")
        write(catalog_file, json.dumps({"schema": 1, "mods": list(entries)}))
        cfg = paths.load_config()
        cfg["catalog_url"] = catalog_file
        paths.save_config(cfg)

    def request(self):
        path = os.path.join(tempfile.mkdtemp(), "r.txt")
        write(path, "meridian-request 1\nmod\tmode\t1.0.0\n")
        return path

    def test_plan_file_lists_the_mods_and_keeps_the_request(self):
        self.use_catalog(self.entry("mode", "1.0.0"))
        request = self.request()
        self.assertEqual(meridian.write_plan(request, lambda m: None), 0)
        with open(request + ".plan", encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual((lines[0], lines[-1], lines[1].split("\t")[:3]),
                         ("meridian-plan 1", "end", ["step", "Mode", "1.0.0"]))
        self.assertTrue(os.path.exists(request))
        self.assertEqual(state.load()["installed"], {})

    def test_install_command_restarts_only_when_everything_is_available(self):
        done = []
        self.use_catalog(self.entry("mode", "1.0.0"))
        code = meridian.install(self.request(), lambda m: None, error=self.fail,
                                restart=lambda steps, cfg, log, ready, keep: done.append([x["id"] for x in steps]))
        self.assertEqual((code, done), (0, [["mode"]]))
        self.use_catalog()
        errors = []
        code = meridian.install(self.request(), lambda m: None, error=errors.append,
                                restart=lambda *a: self.fail("restarted"))
        self.assertEqual((code, len(errors)), (1, 1))

    def test_saying_no_changes_nothing(self):
        request = os.path.join(tempfile.mkdtemp(), "r.txt")
        write(request, "meridian-request 1\nmod\tmode\t1.0.0\n")
        catalog_file = os.path.join(self.dist, "catalog.json")
        write(catalog_file, json.dumps({"schema": 1, "mods": []}))
        cfg = paths.load_config()
        cfg["catalog_url"] = catalog_file
        paths.save_config(cfg)
        asked = []
        code = meridian.prompt(request, lambda m: None, ask=lambda s, p: asked.append((s, p)) or False,
                               error=self.fail)
        self.assertEqual((code, len(asked), state.load()["installed"]), (0, 1, {}))
        self.assertFalse(os.path.exists(request))


if __name__ == "__main__":
    unittest.main()
