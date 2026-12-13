"""Every difference between Windows and Linux, in one place (named so it never shadows the stdlib `platform`).

The same source (and so the same release) runs on both: each function here decides at run time. Windows branches
are the code the manager always had. On Linux the game is still the Windows build, run by Steam through Proton, so
its files (paks, exe, Wwise banks) are identical; only where they are and how programs are started differ.

Steam on Linux comes as one of three kinds, and the kind matters for the launch option (docs/LINUX.md, 11):
  native   Valve's .deb / the distro's `steam` package (apt): ~/.local/share/Steam, ~/.steam/...
  flatpak  com.valvesoftware.Steam: ~/.var/app/com.valvesoftware.Steam/...; games run in its sandbox
  snap     the Snap Store package: ~/snap/steam/common/...
"""
import ctypes
import os
import re
import shutil
import signal
import stat
import subprocess
import sys

WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")

APP_NAME = "SplitgateModManager"
WINDOW_CLASS = APP_NAME             # Tk className: the WM_CLASS Linux desktops match to the menu entry
DESKTOP_FILE = "splitgate-mod-manager.desktop"
LAUNCHER_NAME = "SplitgateModLauncher"
GAME_EXE = "PortalWars-Win64-Shipping.exe"
FLATPAK_ID = "com.valvesoftware.Steam"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def system():
    return "windows" if WINDOWS else "linux" if LINUX else sys.platform


def exe_suffix():
    return ".exe" if WINDOWS else ""


def program(name):
    """A bundled program's file name on this system: repak -> repak.exe on Windows."""
    return name + exe_suffix()


# ---------------------------------------------------------------- folders
def _xdg_data():
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def data_home():
    """The manager's data folder (SGMM_HOME, checked by paths.home, overrides this)."""
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_NAME)
    return os.path.join(_xdg_data(), APP_NAME)


def launcher_dir():
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", LAUNCHER_NAME)
    return os.path.join(_xdg_data(), LAUNCHER_NAME)


# ---------------------------------------------------------------- Steam
def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def _linux_steam_roots():
    """[(root, kind)] in the order to search. ~/.steam/steam is usually a link to one of the others."""
    flat = _home(".var", "app", FLATPAK_ID)
    return [(_home(".local", "share", "Steam"), "native"),
            (_home(".steam", "debian-installation"), "native"),     # Debian/Ubuntu/Mint's apt package
            (_home(".steam", "steam"), "native"),
            (_home(".steam", "root"), "native"),
            (os.path.join(flat, ".local", "share", "Steam"), "flatpak"),
            (os.path.join(flat, "data", "Steam"), "flatpak"),     # older Flatpak layout
            (_home("snap", "steam", "common", ".local", "share", "Steam"), "snap")]


def _windows_steam_roots():
    roots = []
    try:
        import winreg
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(winreg.QueryValueEx(k, val)[0])
            except OSError:
                pass
    except ImportError:
        pass
    roots += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    return [(os.path.normpath(r), "windows") for r in roots if r]


def kind_of_path(path):
    """Which Steam a folder belongs to, from where it is (for roots the table above does not list)."""
    if WINDOWS:
        return "windows"
    real = os.path.realpath(path)
    for prefix, kind in ((_home(".var", "app", FLATPAK_ID), "flatpak"), (_home("snap", "steam"), "snap")):
        p = os.path.realpath(prefix)
        if real == p or real.startswith(p + os.sep):
            return kind
    return "native"


def steam_roots():
    """[(root, kind)] for every Steam install present, each real folder once. kind: windows|native|flatpak|snap."""
    seen, out = set(), []
    for root, kind in (_windows_steam_roots() if WINDOWS else _linux_steam_roots()):
        if not os.path.isdir(os.path.join(root, "steamapps")) and not (WINDOWS and os.path.isdir(root)):
            continue
        real = os.path.normcase(os.path.realpath(root))
        if real in seen:
            continue
        seen.add(real)
        # a link (~/.steam/steam) takes the kind of the folder it really is
        out.append((os.path.normpath(root), kind if WINDOWS else kind_of_path(root) if kind == "native" else kind))
    return out


KIND_TEXT = {"windows": "Windows", "native": "native (apt / distro package)", "flatpak": "Flatpak", "snap": "Snap",
             None: "unknown"}


# ---------------------------------------------------------------- Proton
def proton_prefix(game):
    """The game's Wine prefix (Linux): <library>/steamapps/compatdata/677620/pfx, or None.

    Usually in the game's own library. Steam can keep it in another library though (e.g. when the game sits on an
    NTFS/exFAT disk, which can't hold a Wine prefix, players link or move compatdata to the main disk), so every
    library is checked after the game's own."""
    if WINDOWS or not game:
        return None
    steamapps = os.path.dirname(os.path.dirname(os.path.normpath(game)))     # .../steamapps/common/Splitgate
    places = [steamapps]
    from . import paths                       # (paths imports this module; imported here to avoid a cycle)
    places += [paths.steamapps_of(lib) for lib in paths.steam_libraries()]
    for sa in places:
        pfx = os.path.join(sa, "compatdata", "677620", "pfx")
        if os.path.isdir(pfx):
            return pfx
    return None


def game_saved_dir(game):
    """Where the game (and the script mods inside it) write logs and settings."""
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "PortalWars", "Saved")
    pfx = proton_prefix(game)
    return pfx and os.path.join(pfx, "drive_c", "users", "steamuser", "AppData", "Local", "PortalWars", "Saved")


def in_wine():
    """True when the Windows build runs under Wine: then it would see Wine's fake C:\\ instead of Steam's library."""
    if not WINDOWS:
        return False
    try:
        return hasattr(ctypes.windll.ntdll, "wine_get_version")
    except (AttributeError, OSError):
        return False


def sandboxed_steam(kind):
    """Flatpak and Snap Steam run the launch option inside a sandbox that can't see the manager or its launcher
    (Snap hides every dot-folder of the home folder, Flatpak all of it), so there the launch option carries no
    launcher: the manager applies on every change instead (docs/LINUX.md, section 11, 'basic' mode)."""
    return kind in ("flatpak", "snap")


def _desktop_quote(arg):
    """Exec= quoting from the Desktop Entry spec: double quotes, with \\ " ` $ escaped."""
    return '"%s"' % re.sub(r'([\\"`$])', r"\\\1", arg)


def register_desktop_entry(icon_png, data_dir, program=None):
    """Linux single-file build: put "Splitgate Mod Manager" in the desktop's app menu (~/.local/share/applications),
    pointing at wherever this program is now; rewritten only when that changes (e.g. the player moved it). The icon
    is copied into the data folder, since the build's own files live in a temp folder that goes away. Returns the
    .desktop path, or None when there is nothing to do (Windows, or run from source)."""
    program = program or (sys.executable if getattr(sys, "frozen", False) else None)
    if WINDOWS or not program:
        return None
    icon = os.path.join(data_dir, "icon.png")
    if os.path.isfile(icon_png):
        with open(icon_png, "rb") as f:
            data = f.read()
        try:
            with open(icon, "rb") as f:
                same = f.read() == data
        except OSError:
            same = False
        if not same:
            with open(icon, "wb") as f:
                f.write(data)
    text = ("[Desktop Entry]\nType=Application\nName=Splitgate Mod Manager\n"
            "Comment=Install and manage Splitgate mods\nExec=%s\nIcon=%s\nTerminal=false\nCategories=Game;\n"
            "StartupWMClass=%s\n" % (_desktop_quote(os.path.abspath(program)), icon, WINDOW_CLASS))
    folder = os.path.join(_xdg_data(), "applications")
    path = os.path.join(folder, DESKTOP_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return path
    except OSError:
        pass
    os.makedirs(folder, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path + ".tmp", 0o755)          # some desktops only trust executable launchers
    os.replace(path + ".tmp", path)
    return path


def gamemode_available(kind):
    """Can the game be started through Feral's GameMode (gamemoderun)? Linux only. Flathub's Steam bundles its own
    gamemoderun inside the sandbox (it reaches the host's daemon through a portal), so Flatpak counts as yes;
    otherwise it must be installed on this computer (apt install gamemode)."""
    if WINDOWS:
        return False
    return kind == "flatpak" or shutil.which("gamemoderun") is not None


# ---------------------------------------------------------------- processes
def child_env():
    """Environment for programs we start. The frozen Linux build points LD_LIBRARY_PATH at its own temp folder;
    children (the game, xdg-open, wine) must get the player's own back (PyInstaller's documented advice)."""
    env = dict(os.environ)
    if LINUX and getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = orig
    return env


def reset_dll_search():
    """Windows one-file build: child processes inherit the DLL search path set to our temp folder; reset it."""
    if WINDOWS and getattr(sys, "frozen", False):
        ctypes.windll.kernel32.SetDllDirectoryW(None)


def open_external(target):
    """Open a folder, file or URL (steam://...) with the system's default handler."""
    if WINDOWS:
        os.startfile(target)
        return
    try:
        subprocess.Popen(["xdg-open", target], env=child_env(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except FileNotFoundError:
        raise OSError("xdg-open is not installed")


def make_executable(path):
    """PyInstaller data files lose their exec bit on Linux."""
    if not WINDOWS and os.path.isfile(path):
        mode = os.stat(path).st_mode
        if mode & stat.S_IXUSR == 0:
            os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _game_pids():
    """Linux: pids whose command line runs the game exe. Wine cuts the process NAME to 15 characters, so match the
    command line. Reads /proc directly (no pgrep needed); Flatpak's sandboxed processes are visible here too."""
    me, out = os.getpid(), []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == me:
            continue
        try:
            with open("/proc/%s/cmdline" % d, "rb") as f:
                argv = f.read().split(b"\0")
        except OSError:
            continue
        # argv[0] is the exe itself under Wine; a wrapper only mentioning it later (our launcher, Proton) is not it
        if argv and re.search(rb"(^|[\\/])" + re.escape(GAME_EXE.encode()) + rb"$", argv[0], re.I):
            out.append(int(d))
    return out


def game_running():
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % GAME_EXE, "/NH"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
        return GAME_EXE[:20].lower().encode() in out.lower()
    return bool(_game_pids())


def ask_game_to_close(force):
    """One request to close the game (force: kill it). Waiting is the caller's job."""
    if WINDOWS:
        subprocess.run(["taskkill", "/IM", GAME_EXE] + (["/F"] if force else []), stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return
    for pid in _game_pids():
        try:
            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
        except OSError:
            pass


def start_game_via_steam(app_id):
    open_external("steam://rungameid/%s" % app_id)
