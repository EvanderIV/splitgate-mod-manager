"""Oodle decompression (the game's paks are Oodle-compressed; Splitgate links Oodle statically).

The manager decodes with its BUILT-IN decoder on both systems: bin/sgmm-oodle(.exe), from oodle-native/ (Rust,
oozextract: an open-source reimplementation of Oodle's decoders). It needs no Oodle library and no Wine, and is
verified byte-identical to Oodle's own DLL on all of Splitgate's audio (docs/LINUX.md). The manager no longer looks
for or ships Oodle's proprietary DLL.

Escape hatch, only if a player sets config 'oodle_dll' (tried after the built-in decoder):
  Windows  oo2core_*_win64.dll    loaded in this process (ctypes.WinDLL)
  Linux    liboo2corelinux64.so*  loaded in this process (ctypes.CDLL)
  Linux    oo2core_*_win64.dll    through bin/sgmm-oodle-wine.exe under Wine (oodle-helper/; not bundled by build.py)
"""
import ctypes
import glob
import os
import shutil
import struct
import subprocess

from . import osdep, paths

BUILTIN = "builtin"          # the candidate name paks.oodle_candidates uses for the built-in decoder


class OodleError(RuntimeError):
    """'oodle' in the text: paks._extract_entry then tries the next library."""


class Native:
    """A library this process can load."""

    def __init__(self, path):
        loader = ctypes.WinDLL if osdep.WINDOWS else ctypes.CDLL
        try:
            self.lib = loader(path)
            self.lib.OodleLZ_Decompress.restype = ctypes.c_int64
        except (OSError, AttributeError) as e:
            raise OodleError("oodle library %s could not be loaded: %s" % (path, e))

    def __call__(self, raw, usize):
        out = ctypes.create_string_buffer(usize)
        n = self.lib.OodleLZ_Decompress(raw, ctypes.c_int64(len(raw)), out, ctypes.c_int64(usize),
                                        1, 0, 0, None, 0, None, None, None, 0, 3)
        if n != usize:
            raise OodleError("oodle decompress failed (%d != %d)" % (n, usize))
        return out.raw

    def close(self):
        pass


class Pipe:
    """A helper process that decodes blocks sent on its stdin (protocol: oodle-helper/main.go), one for every block,
    so it starts once."""

    def __init__(self, argv, label, env=None):
        self.label = label
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=env or osdep.child_env())
        except OSError as e:
            raise OodleError("oodle: could not start %s: %s" % (argv[0], e))

    def _read(self, n):
        data = self.proc.stdout.read(n)
        if data is None or len(data) != n:
            raise OodleError("oodle helper stopped (%s)" % self.label)
        return data

    def __call__(self, raw, usize):
        try:
            self.proc.stdin.write(struct.pack("<II", len(raw), usize) + raw)
            self.proc.stdin.flush()
        except OSError:
            raise OodleError("oodle helper stopped (%s)" % self.label)
        n = struct.unpack("<I", self._read(4))[0]
        if n != usize:
            raise OodleError("oodle decompress failed (%s)" % self.label)
        return self._read(n)

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def builtin_path():
    from .compose import resource           # compose imports paks, which imports this module
    return resource("bin", osdep.program("sgmm-oodle"))      # sgmm-oodle.exe on Windows


def builtin_available():
    return os.path.isfile(builtin_path())


class Builtin(Pipe):
    """The built-in decoder (both systems): no Wine, no Oodle library."""

    def __init__(self):
        if not builtin_available():
            raise OodleError("oodle: this build has no built-in decoder")
        super().__init__([osdep.make_executable(builtin_path())], "built-in decoder")


def wine_path(path):
    """Wine maps the Linux root to drive Z:."""
    path = path if path.startswith("/") else os.path.abspath(path)
    return "Z:" + path.replace("/", "\\")


def find_wine(cfg=None):
    """The wine program: config 'wine', then the system's, then one inside a Proton install. None if none."""
    cfg = cfg or paths.load_config()
    if cfg.get("wine") and os.path.isfile(cfg["wine"]):
        return cfg["wine"]
    for name in ("wine", "wine64"):
        found = shutil.which(name)
        if found:
            return found
    found = []
    for lib in paths.steam_libraries():
        for proton in sorted(glob.glob(os.path.join(lib, "steamapps", "common", "Proton*")), reverse=True):
            for rel in (("files", "bin", "wine"), ("files", "bin", "wine64"), ("dist", "bin", "wine"),
                        ("dist", "bin", "wine64")):
                p = os.path.join(proton, *rel)
                if os.path.isfile(p) and os.access(p, os.X_OK):
                    found.append(p)
    return found[0] if found else None


class Wine(Pipe):
    """A Windows DLL decoded by the helper under Wine (Linux fallback)."""

    def __init__(self, dll, cfg=None):
        from .compose import resource
        helper = resource("bin", "sgmm-oodle-wine.exe")
        if not os.path.isfile(helper):
            raise OodleError("oodle: this build has no sgmm-oodle-wine.exe to run %s with" % os.path.basename(dll))
        wine = find_wine(cfg)
        if not wine:
            raise OodleError("oodle: %s is a Windows library and Wine is not installed" % os.path.basename(dll))
        env = osdep.child_env()
        env.update(WINEPREFIX=paths.sub("cache", "wineprefix"), WINEDEBUG="-all",
                   WINEDLLOVERRIDES="mscoree,mshtml=")       # no Mono/Gecko install prompts on the first run
        super().__init__([wine, helper, wine_path(dll)], "Wine could not load %s?" % os.path.basename(dll), env)
        self.dll = dll


def backend(path, cfg=None):
    """The decompressor for this candidate on this system."""
    if path == BUILTIN:
        return Builtin()
    if not osdep.WINDOWS and path.lower().endswith(".dll"):
        return Wine(path, cfg)
    return Native(path)
