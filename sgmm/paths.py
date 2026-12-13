"""Where things live: the manager's data dir, config, and the game install (Steam)."""
import json
import os
import re

from . import osdep

APP_ID = "677620"
GAME_FOLDER = "Splitgate"
EXE_REL = os.path.join("PortalWars", "Binaries", "Win64", "PortalWars-Win64-Shipping.exe")
PAKS_REL = os.path.join("PortalWars", "Content", "Paks")

DEFAULT_CONFIG = {
    "game_dir": None,            # auto-detected from Steam when null
    "catalog_url": "https://eminich.com/downloads/splitgate-mods/catalog.json",
    "auto_apply": True,          # GUI: apply to the game right after any install/remove/enable/priority/options change
    "extra_catalogs": [],        # more catalog URLs (e.g. a private one); each is a URL string or {"url": ..., "auth": {...}}
    "auth": None,                # {"type": "basic", "user": "...", "password": "..."} | {"type": "bearer", "token": "..."}
    "launcher_installed": False, # the small Steam launcher has been set up (see launcher.py)
    "oodle_dll": None,           # optional: an Oodle library to try if the built-in decoder ever fails (oodle.py)
    "wine": None,                # Linux, only with a Windows 'oodle_dll': the wine program (auto-detected when null)
    "launch_args": None,         # the player's own extra game switches, space separated (see launch_args.py)
    "gamemode": None,            # Linux: start the game through gamemoderun? null = keep what the Steam option has
}


def home():
    """Manager data dir. Override with SGMM_HOME (used by the tests)."""
    h = os.environ.get("SGMM_HOME") or osdep.data_home()
    os.makedirs(h, exist_ok=True)
    return h


def sub(*parts):
    p = os.path.join(home(), *parts)
    os.makedirs(p, exist_ok=True)
    return p


def config_path():
    return os.path.join(home(), "config.json")


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(config_path(), encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    with open(config_path(), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def _steam_roots():
    return [r for r, _kind in osdep.steam_roots()]


def steam_library_info():
    """[(library, steam root, kind)] for every Steam library, each once. kind: windows|native|flatpak|snap."""
    libs = []
    for root, kind in osdep.steam_roots():
        libs.append((root, root, kind))
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            p = m.group(1).replace("\\\\", "\\") if osdep.WINDOWS else m.group(1)
            libs.append((os.path.normpath(p), root, kind))
    seen, out = set(), []
    for lib, root, kind in libs:
        # Linux paths are case-sensitive: compare real paths, and lower-case only on Windows
        key = os.path.normcase(os.path.realpath(lib)) if os.path.isdir(lib) else None
        if key and key not in seen:
            seen.add(key)
            out.append((lib, root, kind))
    return out


def steam_libraries():
    return [lib for lib, _root, _kind in steam_library_info()]


def steam_of(game):
    """(steam root, kind) of the Steam that holds this game folder, or (None, None) (e.g. a game_dir set by hand
    outside any library)."""
    if not game:
        return None, None
    real = os.path.normcase(os.path.realpath(game))
    for lib, root, kind in steam_library_info():
        base = os.path.normcase(os.path.realpath(lib))
        if real.startswith(base.rstrip(os.sep) + os.sep):
            return root, kind
    if osdep.LINUX:                     # a hand-set folder inside a known layout still tells the kind
        kind = osdep.kind_of_path(game)
        return None, kind if kind != "native" else None
    return None, None


def steamapps_of(lib):
    """A library's steamapps folder. Old Linux libraries (and some copied from Windows to another disk) spell it
    'SteamApps'; Linux paths are case-sensitive."""
    for name in ("steamapps", "SteamApps"):
        p = os.path.join(lib, name)
        if os.path.isdir(p):
            return p
    return os.path.join(lib, "steamapps")


def _manifest_installdir(steamapps):
    """The game's folder name from Steam's own record (appmanifest_677620.acf), or None when the game isn't there."""
    try:
        with open(os.path.join(steamapps, "appmanifest_%s.acf" % APP_ID), encoding="utf-8", errors="replace") as f:
            m = re.search(r'"installdir"\s+"([^"]+)"', f.read())
    except OSError:
        return None
    return m.group(1) if m else GAME_FOLDER


def find_game(cfg=None):
    """Game install dir (the folder containing PortalWars\\), or None.

    Looks in every Steam library (any disk: libraryfolders.vdf), first where Steam's manifest says the game is
    installed, then the usual folder name in each. A game_dir set by hand wins while it still holds the game; after
    the game moved to another library it is found again there."""
    cfg = cfg or load_config()
    cand = [cfg.get("game_dir")] if cfg.get("game_dir") else []
    libs = [steamapps_of(lib) for lib in steam_libraries()]
    for sa in libs:
        installdir = _manifest_installdir(sa)
        if installdir:
            cand.append(os.path.join(sa, "common", installdir))
    cand += [os.path.join(sa, "common", GAME_FOLDER) for sa in libs]
    for c in cand:
        if c and os.path.isfile(os.path.join(c, EXE_REL)):
            return os.path.normpath(c)
    return None


def exe_path(game):
    return os.path.join(game, EXE_REL)


def paks_dir(game):
    return os.path.join(game, PAKS_REL)
