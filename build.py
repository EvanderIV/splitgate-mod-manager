"""Build the Mod Manager for the system this runs on (Windows or Linux) with PyInstaller.

    python build.py            (Windows)
    python3 build.py           (Linux, e.g. Ubuntu in WSL)

Produces (in dist/):
  Windows: SplitgateModManager.exe (windowed: GUI + Steam launch wrapper) and sgmm.exe (console)
  Linux:   SplitgateModManager (double-click: the window; with arguments: the command line, e.g. `status`).
           On first start it adds itself to the desktop's app menu (osdep.register_desktop_entry).

The source is the same: every OS difference is decided at run time (sgmm/osdep.py). PyInstaller cannot
cross-compile, so a release for both systems is one build on each, put side by side. Build the Linux one on the
oldest distro to support (its glibc is the minimum: Ubuntu 22.04 / Mint 21 gives glibc 2.35).

Go (needed) cross-compiles the small programs into sgmm/bin/ for BOTH systems on every build:
  sgmm-launcher.exe / sgmm-launcher   the Steam launcher (launcher/)
  sgmm-oodle-wine.exe                 the Wine-based Oodle helper (oodle-helper/; a fallback, not bundled)
Both builds also need cargo: sgmm-oodle(.exe), the built-in Oodle decoder (oodle-native/, open-source, no DLL).
bin/repak.exe and bin/repak are prebuilt repak 0.2.3 (bin/README.md).

No build carries Oodle's proprietary DLL any more: the built-in decoder replaces it on both systems.

Licences: every build puts THIRD_PARTY_NOTICES.txt and sgmm-oodle-source.zip (the GPL decoder's source) inside the
program, so the program is all there is to hand over; a copy of the notices is also written beside it in dist/. The
build fails if either is missing from the program (see docs/LICENSES.md).
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENTRY = os.path.join(HERE, "sgmm_entry.py")
WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""
# what each build carries from sgmm/bin/ (keyed by WINDOWS); the licences and README go into both
_COMMON = ["LICENSE-APACHE", "LICENSE-MIT", "README.md"]
BIN_FILES = {True: _COMMON + ["repak.exe", "sgmm-launcher.exe", "sgmm-oodle.exe"],
             # sgmm-oodle: the built-in Oodle decoder (oodle-native/), so Linux needs neither Wine nor an Oodle DLL
             False: _COMMON + ["repak", "sgmm-launcher", "sgmm-oodle"]}


def build(name, windowed, out="dist"):
    sep = os.pathsep                 # PyInstaller's --add-data separator: ';' on Windows, ':' on Linux
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
           "--name", name, "--distpath", os.path.join(HERE, out),
           "--workpath", os.path.join(HERE, "build", name), "--specpath", os.path.join(HERE, "build"),
           "--add-data", "%s%ssgmm/assets" % (os.path.join(HERE, "sgmm", "assets"), sep),
           "--add-data", "%s%ssgmm/ue4ss" % (os.path.join(HERE, "sgmm", "ue4ss"), sep),   # UE4SS, see ue4ss.py
           "--add-data", "%s%ssgmm/licenses" % (os.path.join(HERE, "sgmm", "licenses"), sep),   # notices
           "--hidden-import", "Crypto.Cipher.AES",
           "--hidden-import", "sgmm.vendor.pakinfo", "--hidden-import", "sgmm.vendor.find_aes",
           "--hidden-import", "tkinter", "--hidden-import", "tkinter.ttk", "--hidden-import", "tkinter.filedialog",
           "--hidden-import", "tkinter.messagebox", "--hidden-import", "PIL.ImageTk",
           "--hidden-import", "PIL._tkinter_finder"]     # Linux: ImageTk finds Tk through it (crashed without)
    for name in BIN_FILES[WINDOWS]:              # only this system's programs (plus the Wine helper on Linux)
        cmd += ["--add-data", "%s%ssgmm/bin" % (os.path.join(HERE, "sgmm", "bin", name), sep)]
    if WINDOWS:
        cmd += ["--icon", os.path.join(HERE, "sgmm", "assets", "app.ico")]
    # Linux has no "windowed" program kind: a console program started from a desktop shows no terminal anyway
    cmd.append("--noconsole" if windowed and WINDOWS else "--console")
    cmd.append(ENTRY)
    subprocess.run(cmd, check=True, cwd=HERE)


def go_build(folder, goos, output, ldflags):
    env = dict(os.environ, GOOS=goos, GOARCH="amd64", CGO_ENABLED="0")   # static: runs on any distro
    subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-ldflags", ldflags,
                    "-o", os.path.join(HERE, "sgmm", "bin", output), "."],
                   check=True, cwd=os.path.join(HERE, folder), env=env)


def build_go_programs():
    """Same source + same Go version gives the same file, so the Windows launcher's antivirus approval lasts."""
    go_build("launcher", "windows", "sgmm-launcher.exe", "-s -w -H=windowsgui")
    go_build("launcher", "linux", "sgmm-launcher", "-s -w")
    go_build("oodle-helper", "windows", "sgmm-oodle-wine.exe", "-s -w")


def build_oodle_native():
    """Linux: the built-in Oodle decoder (Rust, needs cargo). Its dependencies are vendored and pinned."""
    target = os.path.join(HERE, "build", "oodle-native")
    subprocess.run(["cargo", "build", "--release", "--target-dir", target], check=True,
                   cwd=os.path.join(HERE, "oodle-native"))
    import shutil
    dst = os.path.join(HERE, "sgmm", "bin", "sgmm-oodle" + EXE)
    shutil.copyfile(os.path.join(target, "release", "sgmm-oodle" + EXE), dst)
    os.chmod(dst, 0o755)


def embedded_legal(folder):
    """What the program carries for its licences: the notices, and the GPL decoder's complete source."""
    sys.path.insert(0, os.path.join(HERE, "tools"))
    import notices
    notices.write(os.path.join(folder, "THIRD_PARTY_NOTICES.txt"))       # everything known before building
    notices.source_zip(os.path.join(folder, "sgmm-oodle-source.zip"))


def check_legal(program):
    """Stop the build if the program is about to go out without them."""
    from PyInstaller.archive.readers import CArchiveReader
    toc = CArchiveReader(program).toc
    inside = {str(n).replace("\\", "/") for n in (toc if isinstance(toc, dict) else [entry[-1] for entry in toc])}
    for name in ("THIRD_PARTY_NOTICES.txt", "sgmm-oodle-source.zip"):
        if "sgmm/licenses/" + name not in inside:
            raise SystemExit("%s lacks %s: it must not be handed out" % (os.path.basename(program), name))


def legal_files(out, program):
    """Beside the program: the complete THIRD_PARTY_NOTICES.txt (on Linux it adds the Ubuntu libraries PyInstaller
    bundled, found in the built program, so ship it with a Linux release) and the manager's own licence."""
    sys.path.insert(0, os.path.join(HERE, "tools"))
    import notices
    result = notices.write(os.path.join(HERE, out, "THIRD_PARTY_NOTICES.txt"), None if WINDOWS else program)
    import shutil
    shutil.copyfile(os.path.join(HERE, "LICENSE"), os.path.join(HERE, out, "LICENSE.txt"))     # the manager's own (MIT)
    if result.missing:
        print("WARNING: licence texts missing (see the end of THIRD_PARTY_NOTICES.txt's contents):")
        for m in result.missing:
            print("  -", m)


if __name__ == "__main__":
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "dist"   # e.g. when the old exe is running
    build_go_programs()
    build_oodle_native()
    embedded_legal(os.path.join(HERE, "sgmm", "licenses"))
    build("SplitgateModManager", True, out)
    if WINDOWS:                   # Linux has no windowed/console split: the one program also takes commands
        build("sgmm", False, out)
    for name in ("SplitgateModManager",) + (("sgmm",) if WINDOWS else ()):
        check_legal(os.path.join(HERE, out, name + EXE))
    legal_files(out, os.path.join(HERE, out, "SplitgateModManager" + EXE))
    names = ("SplitgateModManager" + EXE, "sgmm" + EXE, "LICENSE.txt", "THIRD_PARTY_NOTICES.txt")
    print("built in %s:" % out, ", ".join(n for n in names if os.path.isfile(os.path.join(HERE, out, n))))
