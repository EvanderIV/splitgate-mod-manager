"""Linux support (docs/LINUX.md): Steam detection (native/Flatpak/Snap), the launch option composer, Steam's VDF files,
Oodle under Wine, process checks. Runs on Windows too (Linux is simulated); the parts that need a real Linux skip.

    python -m unittest discover -s tests          (Windows)
    python3 -m unittest discover -s tests         (Linux / WSL)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SGMM_HOME", tempfile.mkdtemp(prefix="sgmm_test_"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quiet  # noqa: E402
quiet.go_quiet()                                  # no windows on your screen, no stolen keyboard

from sgmm import cli, compose, launch_option, oodle, osdep, paths, scripts  # noqa: E402

LINUX_ONLY = unittest.skipUnless(sys.platform.startswith("linux"), "needs Linux")
L = "/home/p/.local/share/SplitgateModLauncher/sgmm-launcher"


def compose_linux(existing, launcher=L, switches=()):
    return launch_option.compose(existing, launcher, linux=True, switches=switches)


# ---------------------------------------------------------------- the launch option
class ComposeLaunchOption(unittest.TestCase):
    """The table in docs/LINUX.md, section 7."""

    def test_linux_table(self):
        q = '"%s"' % L
        cases = [
            ("", 'WINEDLLOVERRIDES="dwmapi=n,b" %s %%command%%' % q),
            ("gamemoderun %command%", 'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %s %%command%%' % q),
            ("PROTON_ENABLE_NVAPI=1 mangohud gamemoderun %command% -dx11",
             'WINEDLLOVERRIDES="dwmapi=n,b" PROTON_ENABLE_NVAPI=1 mangohud gamemoderun %s %%command%% -dx11' % q),
            ('WINEDLLOVERRIDES="d3d11=n" %command%', 'WINEDLLOVERRIDES="d3d11=n;dwmapi=n,b" %s %%command%%' % q),
            ("-NoStartupMovie", 'WINEDLLOVERRIDES="dwmapi=n,b" %s %%command%% -NoStartupMovie' % q),
        ]
        for existing, want in cases:
            with self.subTest(existing=existing):
                self.assertEqual(compose_linux(existing), want)

    def test_pasting_twice_changes_nothing(self):
        once = compose_linux("gamemoderun %command% -dx11")
        self.assertEqual(compose_linux(once), once)
        self.assertEqual(compose_linux('WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %s %%command%%' % L),
                         'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun "%s" %%command%%' % L)

    def test_existing_dwmapi_override_is_kept_as_written(self):
        self.assertEqual(compose_linux("WINEDLLOVERRIDES=dwmapi=n %command%"),
                         'WINEDLLOVERRIDES=dwmapi=n "%s" %%command%%' % L)

    def test_older_manager_wrappers_are_replaced(self):
        for old in ('"/opt/SplitgateModManager" launch -- %command%',
                    '"/usr/bin/python3" -m sgmm launch -- %command%',
                    '"/usr/bin/python3" "/x/mod-manager/sgmm_entry.py" launch -- %command%',
                    '"/old/place/sgmm-launcher" %command%'):
            with self.subTest(old=old):
                self.assertEqual(compose_linux("gamemoderun " + old),
                                 'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun "%s" %%command%%' % L)

    def test_repository_launchers_are_ours(self):
        repo = tempfile.mkdtemp()
        os.makedirs(os.path.join(repo, "mod-manager", "sgmm"))
        line = '"C:\\Python38\\pythonw.exe" "%s" %%command%%' % os.path.join(repo, "launch.py")
        self.assertEqual(launch_option.compose(line, "C:\\L\\sgmm-launcher.exe", linux=False),
                         '"C:\\L\\sgmm-launcher.exe" %command%')
        legacy = 'python "C:\\x\\music-manager\\scripts\\launch.py" %command%'
        self.assertEqual(launch_option.compose(legacy, "C:\\L\\sgmm-launcher.exe", linux=False),
                         '"C:\\L\\sgmm-launcher.exe" %command%')
        other = 'python "C:\\elsewhere\\launch.py" %command%'          # someone else's wrapper stays
        self.assertEqual(launch_option.compose(other, "C:\\L\\sgmm-launcher.exe", linux=False),
                         'python "C:\\elsewhere\\launch.py" "C:\\L\\sgmm-launcher.exe" %command%')

    def test_windows_keeps_options_and_adds_no_dll_override(self):
        L_win = "C:\\Users\\p\\AppData\\Local\\Programs\\SplitgateModLauncher\\sgmm-launcher.exe"
        self.assertEqual(launch_option.compose("", L_win, linux=False), '"%s" %%command%%' % L_win)
        self.assertEqual(launch_option.compose("%command% -windowed", L_win, linux=False),
                         '"%s" %%command%% -windowed' % L_win)

    def test_flatpak_basic_mode_writes_the_switches_instead_of_a_launcher(self):
        self.assertEqual(compose_linux("gamemoderun %command%", None, ["-NoStartupMovie"]),
                         'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %command% -NoStartupMovie')
        line = compose_linux("gamemoderun %command% -nostartupmovie", None, ["-NoStartupMovie"])
        self.assertEqual(line.lower().count("-nostartupmovie"), 1)
        # a mod switched off: its switch goes on the next paste; the player's own words stay
        self.assertEqual(compose_linux('WINEDLLOVERRIDES="dwmapi=n,b" %command% -NoStartupMovie -dx11', None, []),
                         'WINEDLLOVERRIDES="dwmapi=n,b" %command% -dx11')

    def test_quoting_survives(self):
        line = compose_linux("FOO='a b' my\\ wrapper \"x y\" %command% \"-arg=1 2\"")
        self.assertEqual(line, 'WINEDLLOVERRIDES="dwmapi=n,b" FOO=\'a b\' my\\ wrapper "x y" "%s" %%command%% '
                               '"-arg=1 2"' % L)

    def test_gamemode_on_adds_it_after_the_variables(self):
        self.assertEqual(launch_option.compose("PROTON_LOG=1 mangohud %command%", L, True, gamemode=True),
                         'WINEDLLOVERRIDES="dwmapi=n,b" PROTON_LOG=1 gamemoderun mangohud "%s" %%command%%' % L)
        self.assertEqual(launch_option.compose("", None, True, gamemode=True),
                         'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %command%')

    def test_gamemode_on_keeps_the_players_own_placement(self):
        self.assertEqual(launch_option.compose("mangohud gamemoderun %command%", None, True, gamemode=True),
                         'WINEDLLOVERRIDES="dwmapi=n,b" mangohud gamemoderun %command%')

    def test_gamemode_off_removes_it_and_none_keeps_it(self):
        self.assertEqual(launch_option.compose("gamemoderun mangohud %command% -dx11", None, True, gamemode=False),
                         'WINEDLLOVERRIDES="dwmapi=n,b" mangohud %command% -dx11')
        self.assertEqual(launch_option.compose("/usr/bin/gamemoderun %command%", None, True, gamemode=False),
                         'WINEDLLOVERRIDES="dwmapi=n,b" %command%')
        self.assertEqual(launch_option.compose("gamemoderun %command%", None, True, gamemode=None),
                         'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %command%')

    def test_gamemode_is_never_touched_on_windows(self):
        self.assertEqual(launch_option.compose("", "C:\\L.exe", False, gamemode=True), '"C:\\L.exe" %command%')

    def test_has_gamemode_only_counts_before_command(self):
        self.assertTrue(launch_option.has_gamemode("gamemoderun %command%"))
        self.assertFalse(launch_option.has_gamemode("%command% gamemoderun"))
        self.assertFalse(launch_option.has_gamemode(""))

    def test_kept(self):
        self.assertEqual(launch_option.kept('gamemoderun "%s" %%command%% -dx11' % L, True), ["gamemoderun", "-dx11"])


# ---------------------------------------------------------------- Steam's files
LOGINUSERS = '''"users"
{
\t"76561197960265729"
\t{
\t\t"AccountName"\t\t"one"
\t\t"MostRecent"\t\t"%s"
\t}
\t"76561197960265730"
\t{
\t\t"AccountName"\t\t"two"
\t\t"MostRecent"\t\t"%s"
\t}
}
'''

LOCALCONFIG = '''"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"apps"
\t\t\t\t{
\t\t\t\t\t"677620"
\t\t\t\t\t{
\t\t\t\t\t\t"LaunchOptions"\t\t"%s"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
'''


class FakeHome:
    """A fake home folder with Steam installs in it, seen by osdep as a Linux machine."""

    def __init__(self, test):
        self.home = tempfile.mkdtemp(prefix="sgmm_home_")
        test.addCleanup(shutil.rmtree, self.home, True)
        for p in (mock.patch.object(osdep, "_home", lambda *parts: os.path.join(self.home, *parts)),
                  mock.patch.object(osdep, "WINDOWS", False), mock.patch.object(osdep, "LINUX", True)):
            p.start()
            test.addCleanup(p.stop)

    def steam(self, *rel, game=True, libraries=(), prefix=True):
        root = os.path.join(self.home, *rel)
        os.makedirs(os.path.join(root, "steamapps"), exist_ok=True)
        if libraries:
            body = "".join('\t"%d"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n' % (n, lib) for n, lib in enumerate(libraries))
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "w") as f:
                f.write('"libraryfolders"\n{\n%s}\n' % body)
        if game:
            self.game_in(root, prefix)
        return root

    def game_in(self, library, prefix=True):
        game = os.path.join(library, "steamapps", "common", "Splitgate")
        os.makedirs(os.path.dirname(paths.exe_path(game)), exist_ok=True)
        open(paths.exe_path(game), "wb").close()
        if prefix:
            os.makedirs(os.path.join(library, "steamapps", "compatdata", "677620", "pfx"), exist_ok=True)
        return game

    def user(self, root, option, recent=("1", "0"), account="1"):
        os.makedirs(os.path.join(root, "config"), exist_ok=True)
        with open(os.path.join(root, "config", "loginusers.vdf"), "w") as f:
            f.write(LOGINUSERS % recent)
        cfg = os.path.join(root, "userdata", account, "config")
        os.makedirs(cfg, exist_ok=True)
        if option is not None:
            with open(os.path.join(cfg, "localconfig.vdf"), "w") as f:
                f.write(LOCALCONFIG % option.replace("\\", "\\\\").replace('"', '\\"'))


class SteamDetection(unittest.TestCase):
    def setUp(self):
        self.h = FakeHome(self)
        self.cfg = dict(paths.DEFAULT_CONFIG)

    def test_native_steam(self):
        self.h.steam(".local", "share", "Steam")
        game = paths.find_game(self.cfg)
        self.assertTrue(game.endswith(os.path.join("steamapps", "common", "Splitgate")))
        self.assertEqual(paths.steam_of(game)[1], "native")
        self.assertTrue(osdep.proton_prefix(game).endswith(os.path.join("677620", "pfx")))

    def test_debian_apt_package(self):
        self.h.steam(".steam", "debian-installation")
        self.assertEqual(paths.steam_of(paths.find_game(self.cfg))[1], "native")

    def test_flatpak_steam(self):
        self.h.steam(".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam")
        game = paths.find_game(self.cfg)
        root, kind = paths.steam_of(game)
        self.assertEqual(kind, "flatpak")
        self.assertTrue(root.endswith(os.path.join("com.valvesoftware.Steam", ".local", "share", "Steam")))

    def test_snap_steam(self):
        self.h.steam("snap", "steam", "common", ".local", "share", "Steam")
        self.assertEqual(paths.steam_of(paths.find_game(self.cfg))[1], "snap")

    def test_a_flatpak_library_on_another_disk_is_flatpak(self):
        disk = tempfile.mkdtemp(prefix="sgmm_disk_")
        self.addCleanup(shutil.rmtree, disk, True)
        self.h.steam(".var", "app", "com.valvesoftware.Steam", "data", "Steam", game=False, libraries=[disk])
        game = self.h.game_in(disk)
        self.assertEqual(os.path.normcase(paths.find_game(self.cfg)), os.path.normcase(game))
        self.assertEqual(paths.steam_of(game)[1], "flatpak")

    def _disk(self):
        disk = tempfile.mkdtemp(prefix="sgmm_disk_")
        self.addCleanup(shutil.rmtree, disk, True)
        return disk

    def test_game_on_another_disk_with_its_prefix_on_the_main_one(self):
        # e.g. the game on an NTFS hard disk, compatdata kept in the main library (NTFS can't hold a Wine prefix)
        disk = self._disk()
        root = self.h.steam(".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam", game=False,
                            libraries=[disk])
        game = self.h.game_in(disk, prefix=False)
        os.makedirs(os.path.join(root, "steamapps", "compatdata", "677620", "pfx"))
        self.assertEqual(os.path.normcase(paths.find_game(self.cfg)), os.path.normcase(game))
        self.assertTrue(osdep.proton_prefix(game).startswith(root))

    def test_the_manifest_names_the_folder(self):
        disk = self._disk()
        self.h.steam(".local", "share", "Steam", game=False, libraries=[disk])
        game = os.path.join(disk, "steamapps", "common", "Splitgate Arena Warfare")
        os.makedirs(os.path.dirname(paths.exe_path(game)))
        open(paths.exe_path(game), "wb").close()
        with open(os.path.join(disk, "steamapps", "appmanifest_677620.acf"), "w") as f:
            f.write('"AppState"\n{\n\t"appid"\t\t"677620"\n\t"installdir"\t\t"Splitgate Arena Warfare"\n}\n')
        self.assertEqual(os.path.normcase(paths.find_game(self.cfg)), os.path.normcase(game))

    def test_old_steamapps_spelling(self):
        disk = self._disk()
        self.h.steam(".local", "share", "Steam", game=False, libraries=[disk])
        game = os.path.join(disk, "SteamApps", "common", "Splitgate")
        os.makedirs(os.path.dirname(paths.exe_path(game)))
        open(paths.exe_path(game), "wb").close()
        self.assertEqual(os.path.normcase(paths.find_game(self.cfg)), os.path.normcase(game))

    def test_a_moved_game_is_found_again(self):
        disk = self._disk()
        self.h.steam(".local", "share", "Steam", game=False, libraries=[disk])
        game = self.h.game_in(disk)
        self.cfg["game_dir"] = os.path.join(self.h.home, "old", "Splitgate")      # where it was before the move
        self.assertEqual(os.path.normcase(paths.find_game(self.cfg)), os.path.normcase(game))

    def test_no_steam(self):
        self.assertEqual(osdep.steam_roots(), [])
        self.assertIsNone(paths.find_game(self.cfg))

    def test_no_prefix_until_the_game_ran_once(self):
        self.h.steam(".local", "share", "Steam", prefix=False)
        self.assertIsNone(osdep.proton_prefix(paths.find_game(self.cfg)))


class ReadCurrentOption(unittest.TestCase):
    def setUp(self):
        self.h = FakeHome(self)
        self.root = self.h.steam(".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam")
        self.game = paths.find_game(dict(paths.DEFAULT_CONFIG))

    def test_most_recent_account(self):
        self.h.user(self.root, 'gamemoderun %command% -x "y"')
        self.assertEqual(launch_option.current(self.game), ('gamemoderun %command% -x "y"', None))

    def test_no_entry_yet(self):
        self.h.user(self.root, None)
        self.assertEqual(launch_option.current(self.game), ("", None))

    def test_two_accounts_none_recent(self):
        self.h.user(self.root, "a %command%", recent=("0", "0"))
        os.makedirs(os.path.join(self.root, "userdata", "2"))
        text, why = launch_option.current(self.game)
        self.assertEqual(text, "")
        self.assertIn("several", why)

    def test_malformed_file(self):
        self.h.user(self.root, "x")
        with open(os.path.join(self.root, "userdata", "1", "config", "localconfig.vdf"), "w") as f:
            f.write('"UserLocalConfigStore" { "Software" {')
        text, why = launch_option.current(self.game)
        self.assertEqual(text, "")
        self.assertIn("localconfig.vdf", why)

    def test_vdf_details(self):
        d = launch_option.parse_vdf('// comment\n"A" { "b" "1" "C" { "d" "x\\"y\\\\z" } }')
        self.assertEqual(launch_option.get_ci(d, "a", "c", "D"), 'x"y\\z')
        self.assertIsNone(launch_option.get_ci(d, "a", "missing"))


class LaunchPlan(unittest.TestCase):
    """cli.launch_plan picks the mode from the Steam kind."""

    def setUp(self):
        self.h = FakeHome(self)
        self.cfg_before = paths.load_config()
        self.addCleanup(paths.save_config, self.cfg_before)

    def plan(self, root_rel, option):
        root = self.h.steam(*root_rel)
        self.h.user(root, option)
        paths.save_config(dict(self.cfg_before, game_dir=None, gamemode=None))
        with mock.patch.object(launch_option, "_is_repo_launcher", return_value=False):
            return cli.launch_plan()

    def test_flatpak_gets_basic_mode_without_a_launcher(self):
        p = self.plan((".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"), "gamemoderun %command%")
        self.assertEqual((p["mode"], p["kind"]), ("basic", "flatpak"))
        self.assertEqual(p["line"], 'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %command%')
        self.assertEqual(p["kept"], ["gamemoderun"])
        self.assertIn("Flatpak", cli.launch_plan_note(p))

    def test_gamemode_offer(self):
        flat = (".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam")
        with mock.patch.object(osdep.shutil, "which", return_value=None):
            # Flatpak Steam ships gamemoderun itself
            self.assertEqual(self.plan(flat, "%command%")["gamemode"], {"offered": True, "on": False})
            shutil.rmtree(os.path.join(self.h.home, ".var"))
            # native Steam without gamemode installed: only offered when the player already uses it
            native = (".local", "share", "Steam")
            self.assertFalse(self.plan(native, "%command%")["gamemode"]["offered"])
            self.assertEqual(self.plan(native, "gamemoderun %command%")["gamemode"], {"offered": True, "on": True})
        with mock.patch.object(osdep.shutil, "which", return_value="/usr/bin/gamemoderun"):
            self.assertEqual(self.plan(native, "%command%")["gamemode"], {"offered": True, "on": False})

    def test_gamemode_choice_shapes_the_line(self):
        flat = (".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam")
        self.h.user(self.h.steam(*flat), "gamemoderun %command%")
        paths.save_config(dict(self.cfg_before, game_dir=None, gamemode=False))
        p = cli.launch_plan()
        self.assertEqual(p["line"], 'WINEDLLOVERRIDES="dwmapi=n,b" %command%')
        self.assertEqual((p["gamemode"], p["kept"]), ({"offered": True, "on": False}, []))
        line = cli.set_gamemode(True, lambda m: None)
        self.assertEqual(line, 'WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun %command%')
        self.assertIs(paths.load_config()["gamemode"], True)
        self.assertIs(cli._bool_setting("false"), False)               # sgmm config --set gamemode=false

    def test_native_steam_wraps_with_the_manager(self):
        p = self.plan((".local", "share", "Steam"), "gamemoderun %command%")
        self.assertEqual((p["mode"], p["kind"]), ("wrapper", "native"))       # from source: no launcher
        self.assertTrue(p["line"].startswith('WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun "'))
        self.assertTrue(p["line"].endswith(' launch -- %command%'))


# ---------------------------------------------------------------- OS behaviour
class OsBehaviour(unittest.TestCase):
    def test_linux_writes_no_manager_line_for_meridian(self):
        with mock.patch.object(osdep, "WINDOWS", False):
            self.assertEqual(scripts.manager_command(), [])
        with mock.patch.object(osdep, "WINDOWS", True):
            self.assertTrue(scripts.manager_command())

    def test_apply_refused_while_the_game_runs_on_linux(self):
        with mock.patch.object(osdep, "WINDOWS", False), mock.patch.object(osdep, "game_running", return_value=True):
            with self.assertRaises(compose.ComposeError):
                compose.refuse_while_running()
        with mock.patch.object(osdep, "WINDOWS", True), mock.patch.object(osdep, "game_running", return_value=True):
            compose.refuse_while_running()                   # Windows locks the files itself: no check

    def test_program_names(self):
        self.assertEqual(osdep.program("repak"), "repak.exe" if os.name == "nt" else "repak")
        self.assertTrue(os.path.isfile(compose.repak()))

    def test_wine_paths(self):
        self.assertEqual(oodle.wine_path("/home/p/x/oo2core_9_win64.dll"), "Z:\\home\\p\\x\\oo2core_9_win64.dll")

    def test_only_the_built_in_decoder_unless_the_player_names_a_library(self):
        """No more scanning other games for Oodle's proprietary DLL (dropped 2026-11-28, on both systems)."""
        h = FakeHome(self)
        root = h.steam(".local", "share", "Steam")
        libs = []
        for rel in (("GameA", "Engine", "liboo2corelinux64.so.9"), ("GameB", "oo2core_9_win64.dll")):
            p = os.path.join(root, "steamapps", "common", *rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").close()
            libs.append(p)
        from sgmm import paks
        self.assertTrue(oodle.builtin_available())
        self.assertEqual(paks.oodle_candidates(dict(paths.DEFAULT_CONFIG)), [oodle.BUILTIN])
        named = dict(paths.DEFAULT_CONFIG, oodle_dll=libs[1])
        self.assertEqual(paks.oodle_candidates(named), [oodle.BUILTIN, libs[1]])      # the escape hatch, second
        self.assertEqual(paks.describe_oodle(paks.locate_oodle(named)),
                         "built-in decoder (no Wine or Oodle library needed)")


class FirstLinuxTestFindings(unittest.TestCase):
    """Fixes for what the first test on a real Linux machine found (2026-11-28)."""

    def test_x11_wheel_events_scroll_like_the_windows_wheel(self):
        try:
            import tkinter
            root = tkinter.Tk()
        except Exception:
            self.skipTest("no display / Tk")
        from sgmm import gui
        try:
            root.geometry("120x80+20+20")                 # synthetic events only reach a mapped (visible) window
            got = []
            f = tkinter.Frame(root, width=100, height=60)
            f.pack()
            gui.bind_wheel(f, lambda e: got.append(e.delta))
            root.update()
            f.focus_force()
            root.update()
            for ev, kw in (("<Button-4>", {}), ("<Button-5>", {}), ("<MouseWheel>", {"delta": -240})):
                f.event_generate(ev, **kw)
            root.update()
            self.assertEqual(got, [120, -120, -240])
        finally:
            root.destroy()

    def test_script_mods_without_ue4ss_are_not_counted_as_running(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "lua", "Scripts"))
        with open(os.path.join(d, "mod.json"), "w") as f:
            json.dump({"schema": 1, "id": "aeros", "name": "Aeros", "version": "1",
                       "ops": [{"op": "lua", "name": "Aeros", "from": "lua"}]}, f)
        from sgmm import state
        s = dict(json.loads(json.dumps(state.DEFAULT)), installed={"aeros": {"dir": d, "version": "1", "name": "Aeros"}},
                 enabled=["aeros"])
        self.assertEqual(compose.scripts_not_running(s, {"scripts": []}), ["aeros"])
        self.assertEqual(compose.scripts_not_running(s, {"scripts": ["Aeros"]}), [])

    def test_basic_mode_warns_when_steam_lacks_the_new_switches(self):
        logs = []
        plan = {"mode": "basic", "unknown": None, "line": 'WINEDLLOVERRIDES="dwmapi=n,b" %command% -NoStartupMovie'}
        with mock.patch.object(osdep, "WINDOWS", False), mock.patch.object(cli, "launch_plan", return_value=plan), \
                mock.patch.object(launch_option, "current", return_value=('WINEDLLOVERRIDES="dwmapi=n,b" %command%', None)):
            cli._launch_line_check(logs.append)
        self.assertEqual(len(logs), 1)
        self.assertIn("-NoStartupMovie", logs[0])
        logs.clear()
        with mock.patch.object(osdep, "WINDOWS", False), mock.patch.object(cli, "launch_plan", return_value=plan), \
                mock.patch.object(launch_option, "current",
                                  return_value=("WINEDLLOVERRIDES='dwmapi=n,b'  %command% -NoStartupMovie", None)):
            cli._launch_line_check(logs.append)                 # same words, other quoting: no warning
        self.assertEqual(logs, [])

    def test_body_font_is_not_orbitron_when_a_system_font_exists(self):
        try:
            from sgmm import setup_screen
        except ImportError:
            self.skipTest("needs Tk")
        font = setup_screen.body_font(12)
        name = " ".join(font.getname()).lower()
        if any(os.path.isfile(p) for p in setup_screen._body_font_files()):
            self.assertNotIn("orbitron", name)


class DesktopEntry(unittest.TestCase):
    """The Linux build adds itself to the app menu (double-click once, then it's in the menu)."""

    def test_written_quoted_and_kept_up_to_date(self):
        share, data = tempfile.mkdtemp(), tempfile.mkdtemp()
        icon = os.path.join(tempfile.mkdtemp(), "app.png")
        with open(icon, "wb") as f:
            f.write(b"png")
        with mock.patch.object(osdep, "WINDOWS", False), mock.patch.object(osdep, "_xdg_data", return_value=share):
            path = osdep.register_desktop_entry(icon, data, program="/home/p/My Games/SplitgateModManager")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(path, os.path.join(share, "applications", "splitgate-mod-manager.desktop"))
            self.assertIn("Exec=" + osdep._desktop_quote(os.path.abspath("/home/p/My Games/SplitgateModManager")), text)
            self.assertIn("Icon=" + os.path.join(data, "icon.png"), text)
            self.assertIn("StartupWMClass=SplitgateModManager", text)
            self.assertIn("Terminal=false", text)
            with open(os.path.join(data, "icon.png"), "rb") as f:
                self.assertEqual(f.read(), b"png")
            before = os.path.getmtime(path)
            os.utime(path, (before - 100, before - 100))
            osdep.register_desktop_entry(icon, data, program="/home/p/My Games/SplitgateModManager")
            self.assertEqual(os.path.getmtime(path), before - 100)          # unchanged: not rewritten
            osdep.register_desktop_entry(icon, data, program="/opt/sgmm/SplitgateModManager")   # moved
            with open(path, encoding="utf-8") as f:
                self.assertIn(osdep._desktop_quote(os.path.abspath("/opt/sgmm/SplitgateModManager")), f.read())

    def test_nothing_on_windows_or_from_source(self):
        with mock.patch.object(osdep, "WINDOWS", True):
            self.assertIsNone(osdep.register_desktop_entry("x.png", tempfile.mkdtemp(), program="/x"))
        with mock.patch.object(osdep, "WINDOWS", False):
            self.assertIsNone(osdep.register_desktop_entry("x.png", tempfile.mkdtemp()))   # not frozen

    def test_exec_quoting(self):
        self.assertEqual(osdep._desktop_quote('/a b/$x"y`z\\w'), '"/a b/\\$x\\"y\\`z\\\\w"')


@LINUX_ONLY
class LinuxProcesses(unittest.TestCase):
    def test_game_running_matches_the_wine_command_line(self):
        self.assertFalse(osdep.game_running())
        p = subprocess.Popen(["bash", "-c", "exec -a 'Z:\\steam\\PortalWars-Win64-Shipping.exe' sleep 30"])
        self.addCleanup(p.kill)
        for _ in range(50):
            if osdep.game_running():
                break
            time.sleep(0.05)
        self.assertTrue(osdep.game_running())
        osdep.ask_game_to_close(force=False)
        p.wait(timeout=10)
        self.assertFalse(osdep.game_running())

    def test_a_wrapper_naming_the_game_later_is_not_the_game(self):
        p = subprocess.Popen(["bash", "-c", "sleep 30", "PortalWars-Win64-Shipping.exe"])
        self.addCleanup(p.kill)
        time.sleep(0.2)
        self.assertFalse(osdep.game_running())

    def test_oodle_through_a_fake_wine(self):
        """The pipe protocol of oodle-helper/main.go, spoken by a stand-in 'wine' that 'decompresses' by doubling."""
        d = tempfile.mkdtemp()
        fake = os.path.join(d, "wine")
        with open(fake, "w") as f:
            f.write("#!%s\nimport struct, sys\ni, o = sys.stdin.buffer, sys.stdout.buffer\nwhile True:\n"
                    "    h = i.read(8)\n    if len(h) < 8: break\n    c, u = struct.unpack('<II', h)\n"
                    "    data = i.read(c)\n    out = (data * 2)[:u]\n"
                    "    o.write(struct.pack('<I', u if len(out) == u else 0xFFFFFFFF) + (out if len(out) == u else b''))\n"
                    "    o.flush()\n" % sys.executable)
        os.chmod(fake, 0o755)
        helper = os.path.join(d, "sgmm-oodle.exe")
        open(helper, "wb").close()
        with mock.patch.object(compose, "resource", return_value=helper):
            w = oodle.backend(os.path.join(d, "oo2core_9_win64.dll"), dict(paths.DEFAULT_CONFIG, wine=fake))
        self.assertIsInstance(w, oodle.Wine)
        self.assertEqual(w(b"abc", 6), b"abcabc")
        self.assertEqual(w(b"xy", 3), b"xyx")
        with self.assertRaises(oodle.OodleError):
            w(b"a", 5)                                      # the helper reports a failure: next library
        w.close()


class BuiltinOodle(unittest.TestCase):
    """The built-in decoder (oodle-native/, bin/sgmm-oodle[.exe]), both systems: no Wine, no Oodle DLL."""

    def setUp(self):
        if not oodle.builtin_available():
            self.skipTest("bin/sgmm-oodle not built (python3 build.py, or cargo build in oodle-native/)")

    def test_decodes_and_survives_a_bad_block(self):
        d = oodle.Builtin()
        try:
            raw = bytes(range(256)) * 8
            block = b"\x4C\x06" + raw                       # a Kraken stream holding one uncompressed block
            self.assertEqual(d(block, len(raw)), raw)
            with self.assertRaises(oodle.OodleError):
                d(b"\x8C\x0A" + b"\xFF" * 40, 5000)          # garbage: an error answer, not a dead helper
            self.assertEqual(d(block, len(raw)), raw)       # and it keeps working
        finally:
            d.close()

    @unittest.skipUnless(os.environ.get("SGMM_REAL_GAME"), "set SGMM_REAL_GAME=<Splitgate folder> to run")
    def test_real_game_banks_match_the_known_dll_output(self):
        """Verified 2026-11-28: all 199 Oodle files under WwiseAudio decode identically to oo2core_9_win64.dll."""
        import hashlib
        from sgmm import paks
        from sgmm.vendor import pakinfo
        game = os.environ["SGMM_REAL_GAME"]
        pakinfo.KEY = paks.get_key(game)
        pakinfo._OODLE, pakinfo.BACKEND_FACTORY = None, oodle.Builtin
        try:
            for pak in paks.game_paks(game):
                with open(pak, "rb") as f:
                    ft = pakinfo.read_footer(f)
                    try:
                        _m, _n, files = pakinfo.read_index(f, ft)
                    except Exception:
                        continue
                    for name, e in files:
                        if e and name.endswith("WwiseAudio/Windows/English(US)/SB_Announcer.bnk"):
                            data = pakinfo.extract_entry(f, e, ft["compression_methods"])
                            self.assertEqual(hashlib.sha256(data).hexdigest()[:16], "6bea6885828c2444")
                            return
            self.fail("SB_Announcer.bnk not found")
        finally:
            if hasattr(pakinfo._OODLE, "close"):
                pakinfo._OODLE.close()
            pakinfo._OODLE, pakinfo.BACKEND_FACTORY = None, None


@LINUX_ONLY
class LinuxLauncher(unittest.TestCase):
    """The real Linux build of launcher/main.go against fake files."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("go"):
            raise unittest.SkipTest("Go is not installed")
        cls.build = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.build, "sgmm-launcher")
        subprocess.run(["go", "build", "-o", cls.exe, "."], check=True, env=dict(os.environ, CGO_ENABLED="0"),
                       cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "launcher"))

    def test_runs_the_manager_then_the_game_with_switches(self):
        d = tempfile.mkdtemp()
        exe = os.path.join(d, "sgmm-launcher")
        shutil.copy2(self.exe, exe)
        ran, got = os.path.join(d, "ran.txt"), os.path.join(d, "args.txt")
        manager = os.path.join(d, "fake manager")
        with open(manager, "w") as f:
            f.write('#!/bin/sh\necho "$@" > "%s"\n' % ran)
        os.chmod(manager, 0o755)
        with open(os.path.join(d, "launcher.json"), "w") as f:
            json.dump({"version": 2, "manager": manager, "game_dir": "", "args": ["-NoStartupMovie"]}, f)
        code = subprocess.run([exe, "sh", "-c", 'echo "$@" > "%s"; exit 7' % got, "game", "-dx11"],
                              env=dict(os.environ, SGMM_LAUNCHER_QUIET="1"), timeout=60).returncode
        self.assertEqual(code, 7)
        self.assertEqual(open(ran).read().strip(), "launch --")
        self.assertEqual(open(got).read().split(), ["-dx11", "-NoStartupMovie"])


if __name__ == "__main__":
    unittest.main()
