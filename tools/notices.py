"""Write THIRD_PARTY_NOTICES.txt: credit and licence text for every third-party component a build contains.

Run by build.py (twice on Linux: before PyInstaller for the copy inside the program, after it for the complete copy
beside the program, which adds the Ubuntu libraries PyInstaller bundled). Can also be run alone:

    python tools/notices.py [out.txt] [--linux-program dist/SplitgateModManager]

Texts are read from where they really are (files we ship, the Rust crates' own files, the build Python's install,
Go's install, Debian's copyright files) so the notices follow the build instead of going stale. Anything that can't
be found is listed under "MISSING" at the end instead of being skipped silently: a release must have none.
The reasoning and open questions are in docs/LICENSES.md.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))         # mod-manager/
WINDOWS = os.name == "nt"
RULE = "=" * 100


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().strip("\n")


class Text(str):
    """Literal notice text (anything else given to Notices.add is a file path)."""


class Notices:
    def __init__(self):
        self.parts, self.index, self.missing = [], [], []

    def add(self, name, version, licence, used_for, texts, url=""):
        """texts: [(title, file path or Text(...))]; a path that doesn't exist is reported as missing."""
        self.index.append((name, version, licence, used_for))
        body = ["%s\n%s %s\nLicence: %s\nUsed for: %s%s" % (RULE, name, version, licence, used_for,
                                                           "\nHome: " + url if url else "")]
        for title, src in texts:
            if isinstance(src, Text):
                body.append("--- %s ---\n%s" % (title, src))
            elif src and os.path.isfile(src):
                body.append("--- %s ---\n%s" % (title, _read(src)))
            else:
                self.missing.append("%s: %s (%s)" % (name, title, src))
        self.parts.append("\n\n".join(body))

    def render(self, header):
        lines = [header, "", "Contents:"]
        for name, version, licence, used in self.index:
            lines.append("  - %s %s  [%s]  %s" % (name, version, licence, used))
        if self.missing:
            lines += ["", "MISSING licence texts (fix before any public release):"] + ["  - " + m for m in self.missing]
        return "\n".join(lines) + "\n\n" + "\n\n".join(self.parts) + "\n"


# ---------------------------------------------------------------- components we ship as files
def shipped(n):
    bin_dir, ue = os.path.join(HERE, "sgmm", "bin"), os.path.join(HERE, "sgmm", "ue4ss", "ue4ss")
    n.add("repak", "0.2.3", "MIT OR Apache-2.0", "writes the mod pak (bin/repak)",
          [("MIT licence", os.path.join(bin_dir, "LICENSE-MIT")),
           ("Apache License 2.0", os.path.join(bin_dir, "LICENSE-APACHE"))],
          "https://github.com/trumank/repak")
    n.add("UE4SS (RE-UE4SS)", "4.0.0", "MIT", "script loader for script mods, installed into the game on demand",
          [("MIT licence", os.path.join(ue, "LICENSE"))], "https://github.com/UE4SS-RE/RE-UE4SS")
    ue4ss_parts(n)
    n.add("Orbitron font", "", "SIL Open Font License 1.1", "the window's headings",
          [("OFL 1.1", os.path.join(HERE, "sgmm", "assets", "Orbitron-OFL.txt"))],
          "https://github.com/theleagueof/orbitron")


UE4SS_PARTS = [   # (name, version, licence, file in licenses/ue4ss/, home); details and sources: licenses/ue4ss/SOURCES.md
    ("GLFW", "3.3.9", "Zlib", "glfw.txt", "https://github.com/glfw/glfw"),
    ("Dear ImGui", "1.92.1", "MIT", "imgui.txt", "https://github.com/ocornut/imgui"),
    ("ImGuiColorTextEdit", "1.2.0", "MIT", "imguicolortextedit.txt", "https://github.com/UE4SS-RE/ImGuiColorTextEdit"),
    ("IconFontCppHeaders", "", "Zlib", "iconfontcppheaders.txt", "https://github.com/juliettef/IconFontCppHeaders"),
    ("Zydis", "4.1.1", "MIT", "zydis.txt", "https://github.com/zyantific/zydis"),
    ("Zycore", "", "MIT", "zycore.txt", "https://github.com/zyantific/zycore-c"),
    ("PolyHook 2", "", "MIT", "polyhook2.txt", "https://github.com/stevemk14ebr/PolyHook_2_0"),
    ("raw_pdb", "", "BSD-2-Clause", "raw_pdb.txt", "https://github.com/MolecularMatters/raw_pdb"),
    ("fmt", "11.2.0", "MIT", "fmt.txt", "https://github.com/fmtlib/fmt"),
    ("Tracy", "0.10", "BSD-3-Clause", "tracy.txt", "https://github.com/wolfpld/tracy"),
    ("glaze", "6.4.0", "MIT", "glaze.txt", "https://github.com/stephenberry/glaze"),
    ("Lua", "5.4", "MIT", "lua.txt", "https://www.lua.org"),
    ("Droid Sans Fallback font", "", "Apache-2.0", "droid_font_notice.txt", "https://source.android.com"),
]


def ue4ss_parts(n):
    """Third-party code compiled into UE4SS.dll (UE4SS's own release ships only its own licence)."""
    d = os.path.join(HERE, "licenses", "ue4ss")
    for name, version, licence, f, url in UE4SS_PARTS:
        n.add("%s (inside UE4SS)" % name, version, licence, "compiled into UE4SS.dll",
              [("licence", os.path.join(d, f))], url)
    n.add("patternsleuth (inside UE4SS)", "", "MIT OR Apache-2.0 (declared)", "compiled into UE4SS.dll",
          [("Licence statement", Text("Declared MIT OR Apache-2.0 in its Cargo.toml; the project publishes no licence "
                                      "file (https://github.com/trumank/patternsleuth)."))],
          "https://github.com/trumank/patternsleuth")
    n.add("glad (inside UE4SS)", "0.1.36", "Public domain (generated code)", "compiled into UE4SS.dll",
          [("Licence statement", Text("OpenGL loader generated by glad 0.1.36; the glad project states that generated "
                                      "code is public domain (or WTFPL / CC0)."))], "https://github.com/Dav1dde/glad")


# ---------------------------------------------------------------- the Oodle decoder (GPL) and its Rust crates
def _cargo(args):
    return subprocess.run(["cargo"] + args, cwd=os.path.join(HERE, "oodle-native"), check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode("utf-8", "replace")


def oodle_decoder(n):
    n.add("sgmm-oodle (the Mod Manager's built-in Oodle decoder)", "1.0.0", "GPL-3.0-or-later",
          "reads the game's Oodle-compressed files (bin/sgmm-oodle); a separate program, its complete source is "
          "included inside the manager as sgmm-oodle-source.zip",
          [("Why GPL", os.path.join(HERE, "oodle-native", "vendor", "oozextract", "LICENSING.md")),
           ("GNU General Public License v3", os.path.join(HERE, "licenses", "GPL-3.0.txt"))])
    n.add("oozextract", "0.5.7", "MIT (declared; see sgmm-oodle above)",
          "Kraken/Mermaid/Selkie/Leviathan decoding inside sgmm-oodle",
          [("Licence statement", Text("The crate declares license = \"MIT\" in Cargo.toml; its author publishes no licence "
                                 "file or copyright line. It describes itself as a Rust port of ooz by Powzix "
                                 "(https://github.com/powzix/ooz, Copyright (C) 2016 Powzix, GPL-3.0-or-later), "
                                 "which is why sgmm-oodle as a whole is distributed under GPL-3.0-or-later."))],
          "https://github.com/lvlvllvlvllvlvl/oozextract")
    try:
        meta = json.loads(_cargo(["metadata", "--format-version", "1"]))
        used = {line.split(" ")[0] for line in _cargo(["tree", "-e", "normal", "--prefix", "none"]).splitlines()
                if line.strip()}
    except (OSError, subprocess.CalledProcessError, ValueError) as e:
        n.missing.append("Rust crates of sgmm-oodle: cargo metadata failed (%s)" % e)
        return
    for p in sorted(meta["packages"], key=lambda p: p["name"]):
        if p["name"] not in used or p["name"] in ("sgmm-oodle", "oozextract"):
            continue
        d = os.path.dirname(p["manifest_path"])
        files = sorted(f for f in os.listdir(d) if re.match(r"(?i)(licen[cs]e|copying|notice|unlicense)", f))
        n.add(p["name"], p["version"], p.get("license") or "?", "compiled into sgmm-oodle",
              [(f, os.path.join(d, f)) for f in files] or [("licence file", os.path.join(d, "LICENSE"))],
              p.get("repository") or "")
    n.add("Rust standard library", "", "MIT OR Apache-2.0", "compiled into sgmm-oodle",
          [("Statement", Text("Copyright (c) The Rust Project Developers. Licensed under the Apache License, Version 2.0 "
                         "or the MIT license, at your option (texts: see the futures crates above)."))],
          "https://www.rust-lang.org")


# ---------------------------------------------------------------- Go (the Steam launcher)
def go_runtime(n):
    try:
        root = subprocess.run(["go", "env", "GOROOT"], check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL).stdout.decode().strip()
        version = subprocess.run(["go", "env", "GOVERSION"], check=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL).stdout.decode().strip()
    except (OSError, subprocess.CalledProcessError):
        root, version = "", ""
    licence = os.path.join(root, "LICENSE") if root else "go/LICENSE (Go not found)"
    if root and not os.path.isfile(licence) and not WINDOWS:
        # distro Go (e.g. Ubuntu's golang-1.22-go) keeps it in its Debian copyright file instead
        q = subprocess.run(["dpkg", "-S", os.path.realpath(os.path.join(root, "bin", "go"))],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode()
        if q:
            licence = "/usr/share/doc/%s/copyright" % q.split(":")[0].strip()
    n.add("Go standard library", version, "BSD-3-Clause", "compiled into the Steam launcher (bin/sgmm-launcher)",
          [("Go licence", licence)], "https://go.dev")


# ---------------------------------------------------------------- Python and the packages PyInstaller bundles
def _dist_files(dist_name, pattern=r"(?i)licen[cs]e|copying|notice"):
    import importlib.metadata as md
    try:
        dist = md.distribution(dist_name)
    except md.PackageNotFoundError:
        return None, []
    files = [dist.locate_file(f) for f in (dist.files or []) if re.search(pattern, os.path.basename(str(f)))]
    return dist.version, [str(f) for f in files]


def python_side(n):
    v = sys.version.split()[0]
    if WINDOWS:
        base = sys.base_prefix
        n.add("Python", v, "PSF-2.0 (with the licences of the libraries it bundles, below)",
              "runs the manager (bundled by PyInstaller)",
              [("Python licence", os.path.join(base, "LICENSE.txt"))], "https://www.python.org")
        tk = glob.glob(os.path.join(base, "tcl", "tk8*", "license.terms"))
        n.add("Tcl/Tk", "8.6", "Tcl/Tk licence (BSD-style)", "the window (tkinter)",
              [("Tcl/Tk licence", tk[0] if tk else os.path.join(base, "tcl", "tk8.6", "license.terms"))],
              "https://www.tcl-lang.org")
    else:
        n.add("Python", v, "PSF-2.0", "runs the manager (bundled by PyInstaller)",
              [("Statement", Text("Python and the Ubuntu libraries bundled with it are listed with their Debian copyright "
                             "files in the complete THIRD_PARTY_NOTICES.txt beside the program."))],
              "https://www.python.org")
    for name, used in (("Pillow", "images in the window (with the image libraries its wheel bundles)"),
                       ("pycryptodome", "AES, to read the game's encrypted pak index")):
        version, files = _dist_files(name)
        if version is None:
            n.missing.append("%s: not installed in the build Python" % name)
            continue
        n.add(name, version, {"Pillow": "MIT-CMU (HPND) + bundled libraries' licences",
                              "pycryptodome": "BSD-2-Clause / Public Domain"}[name], used,
              [(os.path.basename(f), f) for f in files])
    version, files = _dist_files("pyinstaller", r"(?i)copying")
    n.add("PyInstaller bootloader", version or "", "GPL-2.0-or-later with the PyInstaller bootloader exception",
          "starts the single-file program (no obligations for the program it starts; credited anyway)",
          [(os.path.basename(f), f) for f in files] or [("COPYING", "PyInstaller COPYING.txt (not found)")],
          "https://pyinstaller.org")


# ---------------------------------------------------------------- Linux: Ubuntu libraries inside the program
def _archive_names(program):
    viewer = shutil.which("pyi-archive_viewer") or os.path.join(os.path.dirname(sys.executable), "pyi-archive_viewer")
    out = subprocess.run([viewer, "-l", "-r", program], check=True, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL).stdout.decode("utf-8", "replace")
    return set(re.findall(r"'([^']+\.so(?:\.[0-9.]+)?)'", out))


def _ldconfig():
    out = subprocess.run(["ldconfig", "-p"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode()
    found = {}
    for line in out.splitlines():
        m = re.match(r"\s*(\S+) .*=> (\S+)$", line)
        if m:
            found.setdefault(m.group(1), m.group(2))
    return found


def linux_libraries(n, program):
    """The Ubuntu packages whose libraries PyInstaller put into the program, each with its Debian copyright file.
    Libraries from Pillow's and pycryptodome's wheels (hashed names, abi3 modules) are covered by their entries."""
    names = _archive_names(program)
    libs, dynload = _ldconfig(), "/usr/lib/python%d.%d/lib-dynload" % sys.version_info[:2]
    packages = {}
    for name in sorted(names):
        base = os.path.basename(name)
        inside = "/" + name.replace("\\", "/")
        if re.search(r"-[0-9a-f]{8}\.so", base) or ".abi3." in base or "/PIL/" in inside or "/Crypto/" in inside:
            continue                                   # Pillow's / pycryptodome's own files: their entries cover them
        path = libs.get(base) or (os.path.join(dynload, base) if os.path.isfile(os.path.join(dynload, base)) else None)
        if not path:
            n.missing.append("bundled library %s: not found on the build system" % base)
            continue
        q = subprocess.run(["dpkg", "-S", os.path.realpath(path)], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL).stdout.decode()
        pkg = q.split(":")[0].strip() if q else ""
        if not pkg:
            n.missing.append("bundled library %s: no Ubuntu package owns it" % base)
            continue
        packages.setdefault(pkg, []).append(base)
    for pkg in sorted(packages):
        version = subprocess.run(["dpkg-query", "-W", "-f=${Version}", pkg], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL).stdout.decode().strip()
        n.add("Ubuntu package " + pkg, version, "see its Debian copyright file below",
              "bundled: " + ", ".join(sorted(packages[pkg])),
              [("/usr/share/doc/%s/copyright" % pkg, "/usr/share/doc/%s/copyright" % pkg)])


# ---------------------------------------------------------------- entry points
HEADER = """SPLITGATE MOD MANAGER - THIRD-PARTY SOFTWARE NOTICES

The Splitgate Mod Manager is (c) 2026 Evan Minich, released under the MIT licence (the first entry below).
Splitgate is a trademark of 1047 Games; this is an unofficial fan project, not affiliated with or endorsed by 1047
Games. The Splitgate artwork in the window belongs to 1047 Games and is not covered by the MIT licence.

The Splitgate Mod Manager contains or uses the third-party components below. Each is listed with its version,
licence, what it is used for, and the full licence text its authors require to accompany it.

The built-in Oodle decoder (sgmm-oodle) is a separate program distributed under the GNU GPL version 3 or later;
its complete source code is included inside the manager (sgmm-oodle-source.zip). To save a copy, click the "i"
beside the version number and choose "Save Source Code", or run: sgmm licenses --source <folder>

The manager does not contain or redistribute any part of Splitgate or of Oodle's proprietary library."""


def build(linux_program=None):
    n = Notices()
    n.add("Splitgate Mod Manager (this program)", "", "MIT", "everything not listed below",
          [("MIT licence", os.path.join(HERE, "LICENSE"))])
    shipped(n)
    oodle_decoder(n)
    go_runtime(n)
    python_side(n)
    if linux_program:
        linux_libraries(n, linux_program)
    return n


def write(path, linux_program=None):
    n = build(linux_program)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(n.render(HEADER))
    return n


# points cargo at the dependencies carried in the archive, so it builds with nothing downloaded
CARGO_CONFIG = """[source.crates-io]
replace-with = "carried"

[source.carried]
directory = "crates"
"""


def source_zip(path):
    """sgmm-oodle-source.zip: the decoder's complete corresponding source (GPL), without build output: our code, the
    vendored oozextract, and every other crate compiled into it (gathered by `cargo vendor`, at Cargo.lock's
    versions)."""
    import shutil
    import subprocess
    import tempfile
    import zipfile
    root = os.path.join(HERE, "oodle-native")
    work = tempfile.mkdtemp(prefix="sgmm_source_")
    try:
        crates = os.path.join(work, "crates")
        subprocess.run(["cargo", "vendor", "--locked", "--versioned-dirs", crates], cwd=root, check=True,
                       stdout=subprocess.DEVNULL)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for top, inside in ((root, ""), (crates, "crates")):
                for dp, dn, fn in os.walk(top):
                    dn[:] = [d for d in dn if d not in ("target", ".git")]
                    for f in fn:
                        full = os.path.join(dp, f)
                        z.write(full, os.path.join("sgmm-oodle-source", inside, os.path.relpath(full, top)))
            z.writestr("sgmm-oodle-source/.cargo/config.toml", CARGO_CONFIG)
            z.write(os.path.join(HERE, "licenses", "GPL-3.0.txt"), "sgmm-oodle-source/COPYING")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return path


if __name__ == "__main__":
    args = sys.argv[1:]
    prog = args[args.index("--linux-program") + 1] if "--linux-program" in args else None
    out = next((a for a in args if not a.startswith("--") and a != prog), "THIRD_PARTY_NOTICES.txt")
    result = write(out, prog)
    print("wrote %s: %d components%s" % (out, len(result.index),
                                         "; MISSING: %d" % len(result.missing) if result.missing else ""))
    for m in result.missing:
        print("  missing:", m)
