"""Third-party notices (tools/notices.py, docs/LICENSES.md): every component credited, nothing missing."""
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))
os.environ.setdefault("SGMM_HOME", tempfile.mkdtemp(prefix="sgmm_test_"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quiet  # noqa: E402
quiet.go_quiet()                                  # no windows on your screen, no stolen keyboard

import notices  # noqa: E402
from sgmm import cli  # noqa: E402


@unittest.skipUnless(shutil.which("cargo") and shutil.which("go"), "needs cargo and go (as build.py does)")
class Notices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.n = notices.build()
        cls.text = cls.n.render(notices.HEADER)

    def test_nothing_is_missing(self):
        missing = self.n.missing
        try:
            import PyInstaller  # noqa: F401  (only the build Python needs it; tests may run under another)
        except ImportError:
            missing = [m for m in missing if not m.startswith("PyInstaller")]
        self.assertEqual(missing, [])

    def test_every_bundled_component_is_credited(self):
        names = [i[0] for i in self.n.index]
        for want in ("repak", "UE4SS (RE-UE4SS)", "Orbitron font", "oozextract", "Go standard library",
                     "Rust standard library", "Python", "Pillow", "pycryptodome", "PyInstaller bootloader"):
            self.assertIn(want, names)
        self.assertTrue(any(n.startswith("sgmm-oodle") for n in names))
        self.assertTrue({"bytemuck", "bytes", "wide", "safe_arch", "log"} <= set(names))   # the decoder's crates
        self.assertTrue({"GLFW (inside UE4SS)", "Dear ImGui (inside UE4SS)", "Zydis (inside UE4SS)",
                         "Lua (inside UE4SS)", "patternsleuth (inside UE4SS)"} <= set(names))
        self.assertTrue(any(n.startswith("Splitgate Mod Manager") for n in names))      # our own MIT licence
        self.assertIn("Copyright (c) 2026 Evan Minich", self.text)

    def test_the_decoder_is_gpl_with_the_full_text(self):
        entry = next(i for i in self.n.index if i[0].startswith("sgmm-oodle"))
        self.assertEqual(entry[2], "GPL-3.0-or-later")
        self.assertIn("GNU GENERAL PUBLIC LICENSE", self.text)
        self.assertIn("Version 3, 29 June 2007", self.text)
        self.assertIn("Powzix", self.text)

    def test_licence_texts_are_included_not_just_named(self):
        self.assertIn("Permission is hereby granted, free of charge", self.text)       # MIT
        self.assertIn("Apache License", self.text)
        self.assertIn("SIL OPEN FONT LICENSE", self.text.upper())
        self.assertIn("Copyright (c) 2022 Narknon", self.text)                          # UE4SS


@unittest.skipUnless(shutil.which("cargo"), "needs cargo (as build.py does)")
class SourceZip(unittest.TestCase):
    def test_the_gpl_decoder_ships_its_complete_source(self):
        path = notices.source_zip(os.path.join(tempfile.mkdtemp(), "sgmm-oodle-source.zip"))
        names = zipfile.ZipFile(path).namelist()
        for want in ("sgmm-oodle-source/Cargo.toml", "sgmm-oodle-source/Cargo.lock", "sgmm-oodle-source/src/main.rs",
                     "sgmm-oodle-source/vendor/oozextract/Cargo.toml", "sgmm-oodle-source/vendor/oozextract/LICENSING.md",
                     "sgmm-oodle-source/COPYING"):
            self.assertIn(want, names)
        self.assertTrue(any(n.startswith("sgmm-oodle-source/vendor/oozextract/src/algorithm/") for n in names))
        self.assertFalse(any("/target/" in n for n in names))                   # no build output
        # every crate Cargo.lock takes from the registry is in the archive, and cargo is told to use those
        with open(os.path.join(HERE, "oodle-native", "Cargo.lock"), encoding="utf-8") as f:
            blocks = f.read().split("[[package]]")
        wanted = [re.findall(r'^(?:name|version) = "([^"]+)"', b, re.M) for b in blocks if "registry+" in b]
        self.assertTrue(wanted)
        for name, version in wanted:
            self.assertIn("sgmm-oodle-source/crates/%s-%s/Cargo.toml" % (name, version), names)
        self.assertIn("sgmm-oodle-source/.cargo/config.toml", names)


@unittest.skipUnless(shutil.which("cargo"), "needs cargo (as build.py does)")
class SavingTheSource(unittest.TestCase):
    def test_the_source_inside_the_program_can_be_saved(self):
        inside = notices.source_zip(os.path.join(tempfile.mkdtemp(), cli.SOURCE))
        folder = tempfile.mkdtemp()
        with mock.patch.object(cli.compose, "resource", return_value=inside):
            self.assertEqual(cli.save_source(folder), os.path.join(folder, cli.SOURCE))          # into a folder
            named = os.path.join(folder, "mine.zip")
            self.assertEqual(cli.save_source(named), named)                                      # or as a file
        self.assertIn("sgmm-oodle-source/COPYING", zipfile.ZipFile(named).namelist())
        with mock.patch.object(cli.compose, "resource", return_value=os.path.join(folder, "nope.zip")):
            self.assertIsNone(cli.save_source(folder))

    def test_the_licences_window_offers_both(self):
        try:
            import tkinter
            tkinter.Tk().destroy()
        except Exception:
            self.skipTest("no display")
        from sgmm import gui, paths
        before = paths.load_config()
        paths.save_config(dict(before, catalog_url=os.path.join(tempfile.mkdtemp(), "none.json")))
        a = gui.App()
        try:
            if a.setup:
                a.setup.destroy()
            picked = []
            a.open_notices, a.save_source = lambda: picked.append("notices"), lambda: picked.append("source")
            for tag in ("notices", "source"):
                a.on_licenses()
                a.update()
                box = a.modal.box
                x1, y1, x2, y2 = box.bbox(tag)
                for event in ("<Motion>", "<Button-1>", "<ButtonRelease-1>"):
                    box.event_generate(event, x=(x1 + x2) // 2, y=(y1 + y2) // 2)
                a.update()
                self.assertIsNone(a.modal)
            self.assertEqual(picked, ["notices", "source"])
        finally:
            a.destroy()
            paths.save_config(before)


class FindingTheNotices(unittest.TestCase):
    def test_beside_the_program_first_then_inside_it(self):
        exe_dir = tempfile.mkdtemp()
        inside = os.path.join(tempfile.mkdtemp(), cli.NOTICES)
        open(inside, "w").close()
        with mock.patch.object(cli.compose, "resource", return_value=inside), \
                mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", os.path.join(exe_dir, "SplitgateModManager")):
            self.assertEqual(cli.licenses_file(), inside)
            beside = os.path.join(exe_dir, cli.NOTICES)
            open(beside, "w").close()
            self.assertEqual(cli.licenses_file(), beside)
        with mock.patch.object(cli.compose, "resource", return_value=os.path.join(exe_dir, "nope.txt")):
            self.assertIsNone(cli.licenses_file())


if __name__ == "__main__":
    unittest.main()
