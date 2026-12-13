"""The small Steam launcher (launcher/main.go): install it, keep it pointed at this manager, notice if it vanishes.

It lives apart from both the manager and its data folder, so either can be moved or deleted and the game still
starts. Everything it needs is written beside it in launcher.json (including extra game switches); it contains no
mod logic.
"""
import hashlib
import json
import os
import shutil
import sys

from . import compose, exepatch, launch_args, osdep, paths, state

EXE_NAME = osdep.program("sgmm-launcher")       # sgmm-launcher.exe on Windows, sgmm-launcher on Linux
VERSION = 2                      # raise when launcher/main.go changes, so installed copies get replaced
BLOCKED = ("Windows would not allow the Steam launcher to be written or read, most likely because Windows Security "
           "quarantined it. Open Virus & threat protection > Protection history, allow it (only if you got this "
           "manager from someone you trust), then try again." if osdep.WINDOWS else
           "The Steam launcher could not be written or read.")


class LauncherError(RuntimeError):
    pass


def directory():
    if os.environ.get("SGMM_LAUNCHER_DIR"):
        return os.environ["SGMM_LAUNCHER_DIR"]
    if os.environ.get("SGMM_HOME"):                         # isolated (test) setups stay isolated
        return os.path.join(os.environ["SGMM_HOME"], "launcher")
    return osdep.launcher_dir()


def exe():
    return os.path.join(directory(), EXE_NAME)


def bundled():
    return compose.resource("bin", EXE_NAME)


def available():
    """Only the built manager uses the launcher: from source there is no manager exe for it to call. Flatpak and
    Snap Steam can't see it at all (cli.launch_plan uses no launcher there)."""
    return bool(getattr(sys, "frozen", False)) and os.path.isfile(bundled())


def _digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def installed_version():
    try:
        with open(os.path.join(directory(), "launcher.json"), encoding="utf-8") as f:
            return int(json.load(f).get("version", 0))
    except (OSError, ValueError):
        return 0


def _write_settings(cfg, version):
    game = paths.find_game(cfg)
    manager = os.path.abspath(sys.executable)
    windowed = os.path.join(os.path.dirname(manager), osdep.program("SplitgateModManager"))
    if getattr(sys, "frozen", False) and os.path.isfile(windowed):      # also when run as the console sgmm.exe
        manager = windowed
    data = {"version": version, "manager": manager, "game_dir": game or "",
            "args": launch_args.collect(state.load(), cfg)[0],
            "exe": paths.EXE_REL, "pak": os.path.join(paths.PAKS_REL, compose.PAK_NAME),
            "sites": exepatch.SITES, "patched": exepatch.PATCHED.hex()}
    tmp = os.path.join(directory(), "launcher.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, os.path.join(directory(), "launcher.json"))


def _copy():
    """Write the launcher, leaving an identical file untouched (so an antivirus approval of it stays valid)."""
    dst = exe()
    if os.path.isfile(dst) and _digest(dst) == _digest(bundled()):
        osdep.make_executable(dst)
        return
    shutil.copyfile(bundled(), dst + ".tmp")
    osdep.make_executable(dst + ".tmp")
    os.replace(dst + ".tmp", dst)


def install():
    cfg = paths.load_config()
    try:
        os.makedirs(directory(), exist_ok=True)
        if installed_version() <= VERSION or not os.path.isfile(exe()):      # never replace a newer launcher
            _copy()
        _write_settings(cfg, max(VERSION, installed_version()))
        _digest(exe())                                                        # fails if it was blocked on arrival
    except OSError as e:
        raise LauncherError("%s (%s)" % (BLOCKED, e))
    cfg["launcher_installed"] = True
    paths.save_config(cfg)
    return exe()


def status(cfg=None):
    """'none' (never installed) | 'ok' | 'missing' | 'blocked'."""
    cfg = cfg or paths.load_config()
    if not cfg.get("launcher_installed"):
        return "none"
    if not os.path.isfile(exe()):
        return "missing"
    try:
        _digest(exe())
    except OSError:
        return "blocked"
    return "ok"


def refresh():
    """Called when the built manager starts, applies or launches: record where it is now and which switches to add,
    and update an older launcher. Never recreates a launcher that disappeared - the window reports that instead."""
    if not available() or status() != "ok":
        return
    version = installed_version()
    if version < VERSION:
        try:
            _copy()
            version = VERSION
        except OSError:          # it is running right now (it called us to apply): update it another time
            pass
    try:
        _write_settings(paths.load_config(), version)
    except OSError:
        pass


def remove():
    for name in (EXE_NAME, "launcher.json", "launcher.log", "warned.txt"):
        try:
            os.remove(os.path.join(directory(), name))
        except FileNotFoundError:
            pass
        except OSError as e:
            raise LauncherError("could not remove the launcher (is Splitgate still running?): %s" % e)
    try:
        os.rmdir(directory())
    except OSError:
        pass
    cfg = paths.load_config()
    cfg["launcher_installed"] = False
    paths.save_config(cfg)
