import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SGMM_HOME", tempfile.mkdtemp())

from sgmm import cli, launch_args, launcher, paths, state  # noqa: E402


def mod(mid, args, options=None):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "mod.json"), "w") as f:
        json.dump({"schema": 1, "id": mid, "name": mid, "version": "1", "ops": [], "options": options or {},
                   "launch": {"args": args}}, f)
    return {"dir": d, "version": "1", "name": mid}


def state_with(**mods):
    return dict(json.loads(json.dumps(state.DEFAULT)), installed=mods, enabled=list(mods))


SKIP = {"skip": {"type": "bool", "default": True}}
WHEN = [{"arg": "-NoStartupMovie", "when": "skip"}]


class Collect(unittest.TestCase):
    def test_follows_the_option_and_enabled_state(self):
        s = state_with(a=mod("a", WHEN, SKIP))
        self.assertEqual(launch_args.collect(s, {}), (["-NoStartupMovie"], []))
        s["options"]["a"] = {"skip": False}
        self.assertEqual(launch_args.collect(s, {}), ([], []))
        s["options"]["a"] = {"skip": True}
        s["enabled"] = []
        self.assertEqual(launch_args.collect(s, {}), ([], []))

    def test_a_mod_only_gets_approved_switches(self):
        s = state_with(a=mod("a", ["-ExecCmds=quit", "-nostartupmovie", {"arg": "-NoStartupMovie -log"}, 5]))
        switches, warnings = launch_args.collect(s, {})
        self.assertEqual(switches, ["-NoStartupMovie"])
        self.assertEqual(len(warnings), 3)

    def test_repeats_are_dropped_and_the_players_own_are_kept(self):
        s = state_with(a=mod("a", ["-NoStartupMovie"]), b=mod("b", ["-NoStartupMovie"]))
        cfg = {"launch_args": "-windowed  -NOSTARTUPMOVIE"}
        self.assertEqual(launch_args.collect(s, cfg)[0], ["-NoStartupMovie", "-windowed"])
        self.assertEqual(launch_args.extend(["game.exe", "-Windowed"], ["-NoStartupMovie", "-windowed"]),
                         ["game.exe", "-Windowed", "-NoStartupMovie"])

    def test_broken_or_missing_mods_add_nothing(self):
        s = state_with(a=mod("a", "-NoStartupMovie"), gone={"dir": os.path.join(tempfile.mkdtemp(), "no")})
        switches, warnings = launch_args.collect(s, {})
        self.assertEqual(switches, [])
        self.assertEqual(len(warnings), 2)


class Wiring(unittest.TestCase):
    def setUp(self):
        home = mock.patch.dict(os.environ, {"SGMM_HOME": tempfile.mkdtemp()})
        home.start()
        self.addCleanup(home.stop)
        os.environ.pop("SGMM_LAUNCHER_DIR", None)
        state.save(state_with(a=mod("a", WHEN, SKIP)))

    def test_launching_without_the_small_launcher_adds_them(self):
        with mock.patch.object(cli, "do_apply"), mock.patch.object(cli.subprocess, "call", return_value=3) as call:
            self.assertEqual(cli.do_launch(["game.exe"], lambda m: None), 3)
        self.assertEqual(call.call_args[0][0], ["game.exe", "-NoStartupMovie"])

    def installed_launcher(self, version):
        bundled = os.path.join(tempfile.mkdtemp(), "new.exe")
        with open(bundled, "wb") as f:
            f.write(b"new")
        os.makedirs(launcher.directory())
        with open(launcher.exe(), "wb") as f:
            f.write(b"old")
        with open(os.path.join(launcher.directory(), "launcher.json"), "w") as f:
            json.dump({"version": version}, f)
        paths.save_config(dict(paths.load_config(), launcher_installed=True))
        for name, value in (("available", True), ("bundled", bundled)):
            p = mock.patch.object(launcher, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def settings(self):
        with open(os.path.join(launcher.directory(), "launcher.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_the_launcher_is_updated_and_told_the_switches(self):
        self.installed_launcher(1)
        launcher.refresh()
        self.assertEqual((self.settings()["version"], self.settings()["args"]), (2, ["-NoStartupMovie"]))
        self.assertEqual(open(launcher.exe(), "rb").read(), b"new")

    def test_a_running_launcher_keeps_its_version_but_still_gets_the_settings(self):
        self.installed_launcher(1)
        with mock.patch.object(launcher, "_copy", side_effect=PermissionError("in use")):
            launcher.refresh()
        self.assertEqual((self.settings()["version"], self.settings()["args"]), (1, ["-NoStartupMovie"]))


if __name__ == "__main__":
    unittest.main()
