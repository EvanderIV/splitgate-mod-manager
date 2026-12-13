"""Command line for the Splitgate Mod Manager (also the Steam launch wrapper and the GUI's engine)."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import traceback

from . import (__version__, catalog, compose, deps, exepatch, history, launch_args, launch_option, launcher, osdep,
               paks, paths, session, state, ue4ss)


# ---------------------------------------------------------------- logging
class Log:
    def __init__(self, to_console=True):
        self.path = os.path.join(paths.sub("logs"), "sgmm.log")
        self.console = to_console and sys.stdout is not None

    def __call__(self, msg):
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except OSError:
            pass
        if self.console:
            try:
                print(msg, flush=True)
            except OSError:      # the reader closed the pipe (e.g. `| head`); not an error for us
                self.console = False


def need_game(cfg):
    g = paths.find_game(cfg)
    if not g:
        example = ("C:\\...\\steamapps\\common\\Splitgate" if osdep.WINDOWS else
                   "/home/you/.local/share/Steam/steamapps/common/Splitgate")
        raise SystemExit("Splitgate not found. Set it with:  sgmm config --set game_dir=\"%s\"" % example)
    return g


def parse_value(spec, raw):
    t = spec.get("type", "string")
    if t == "int":
        v = int(raw)
        if "min" in spec and v < spec["min"] or "max" in spec and v > spec["max"]:
            raise ValueError("%s must be between %s and %s" % (raw, spec.get("min"), spec.get("max")))
        return v
    if t == "float":
        v = float(raw)
        if v != v or "min" in spec and v < spec["min"] or "max" in spec and v > spec["max"]:
            raise ValueError("%s must be between %s and %s" % (raw, spec.get("min"), spec.get("max")))
        return v
    if t == "bool":
        return str(raw).lower() in ("1", "true", "yes", "on")
    if t == "choice" and raw not in spec["choices"]:
        raise ValueError("choose one of %s" % spec["choices"])
    return raw


# ---------------------------------------------------------------- commands (shared with the GUI)
def do_status(log=print):
    cfg, s = paths.load_config(), state.load()
    game = paths.find_game(cfg)
    log("Splitgate Mod Manager %s" % __version__)
    log("data folder : %s" % paths.home())
    if not game:
        log("game        : NOT FOUND")
        return
    ep = paths.exe_path(game)
    st = exepatch.status(ep)
    log("game        : %s" % game)
    log("system      : %s, Steam %s" % (osdep.system(), osdep.KIND_TEXT.get(paths.steam_of(game)[1] or
                                                                        ("windows" if osdep.WINDOWS else None))))
    if not osdep.WINDOWS:
        log("proton      : %s" % (osdep.proton_prefix(game) or "no prefix yet (start the game once through Steam)"))
    note = ""
    if st["state"] == "original":
        note = " (%s)" % (st["known_build"] or "UNKNOWN BUILD - patching disabled")
    log("exe patch   : %s%s" % (st["state"], note))
    oodle = paks.locate_oodle(cfg)
    log("oodle       : %s" % (paks.describe_oodle(oodle) if oodle else
                                 "NOT FOUND (needed once to read the game's compressed paks)"))
    if compose.legacy_present(game):
        log("WARNING     : old standalone music pak present -> run 'sgmm adopt-legacy'")
    dep = s["deployed"]
    log("deployed    : %s" % ("%s (sha %s...)" % (compose.PAK_NAME, dep["sha256"][:12]) if dep else "nothing"))
    if not s["installed"]:
        log("mods        : none installed")
    log("ue4ss       : %s" % ue4ss.describe(game, s))
    if s.get("scripts"):
        from . import scripts
        stubs = len(s["scripts"]) - len(scripts.running_names(s))
        log("script mods : %s%s" % (", ".join(scripts.running_names(s)),
                                    " (+%d hot-load placeholder(s))" % stubs if stubs else ""))
    switches = launch_args.collect(s, cfg)[0]
    if switches:
        log("game args   : %s" % " ".join(switches))
    for mid in reversed(state.ranked(s)):      # highest priority first
        info = s["installed"][mid]
        flag = "ON " if mid in s["enabled"] else "off"
        opts = state.option_values(s, mid)
        log("  [%s] #%-2d %-16s v%-8s %s" % (flag, state.priority(s, mid), mid, info["version"],
                                            json.dumps(opts) if opts else ""))


def do_apply(log=print, rotate=True, reuse_fresh=False, fresh=False):
    """fresh: the game is about to be started by us (Meridian's restart), so the launch apply that Steam's launcher
    triggers next may skip the work (compose.mark_fresh). reuse_fresh: this IS that launch apply."""
    cfg, s = paths.load_config(), state.load()
    game = need_game(cfg)
    if not reuse_fresh:                     # the launch apply runs before the game starts, by design
        compose.refuse_while_running()
    history.sync(s)                         # a linked folder may have been rebuilt since the last apply
    session.expire(s, log)                  # crash safety: lobby mods never outlive MAX_AGE
    if reuse_fresh:                         # a game start that isn't Meridian's restart: the lobby is over
        session.at_launch(s, compose.fresh_pending(s), log)
    try:
        with session.applied(s) as eff:
            report = compose.apply(game, eff, cfg, log, rotate, reuse_fresh=reuse_fresh)
            report["not_running"] = compose.scripts_not_running(eff, report) if report.get("mods") else []
        if fresh:
            compose.mark_fresh(s)
    finally:
        state.save(s)                       # also records a pak that apply removed before failing
    launcher.refresh()
    switches, warnings = launch_args.collect(s, cfg)
    for w in warnings:
        log("warning: " + w)
    if switches:
        log("game starts with: %s" % " ".join(switches))
    off = report.get("not_running", [])
    n = len(report.get("mods", [])) - len(off)
    if report.get("rotation"):
        log("playlists rotated: %s" % ", ".join("%s(%d tracks, start %d)" % (b.split("/")[-1], nt, st)
                                                 for b, nt, st in report["rotation"]))
    if off:
        log("Applied: %d mod(s) active in the game. NOT running: %s (script mods need UE4SS in the game)"
            % (n, ", ".join(off)))
    else:
        log("Applied: %d mod(s) active in the game%s" % (n, "" if n else " (the manager's pak was removed)"))
    _launch_line_check(log)
    return report


def _launch_line_check(log):
    """Flatpak/Snap Steam (no launcher): the game switches live in Steam's launch option, so tell the player when
    what Steam has differs from what the mods now need. Steam saves the option when it writes its settings (at the
    latest when it closes), so a just-pasted line can still show as different until then."""
    if osdep.WINDOWS:
        return
    try:
        plan = launch_plan()
        if plan["mode"] != "basic" or plan["unknown"]:
            return
        existing = launch_option.current()[0]
    except Exception:
        return
    if launch_option.normalized(existing) != launch_option.normalized(plan["line"]):
        log("warning: Steam's launch option for Splitgate needs updating (the mods' game switches changed). "
            "Paste this into Splitgate → Properties → Launch Options: " + plan["line"])


def do_prepare(log=print):
    """Quick restart, step 1 (game still running): compose into the manager's data folder only."""
    cfg, s = paths.load_config(), state.load()
    game = need_game(cfg)
    history.sync(s)
    try:
        with session.applied(s) as eff:
            return compose.prepare(game, eff, cfg, log)
    finally:
        state.save(s)


def do_deploy_prepared(log=print):
    """Quick restart, step 2 (game closed): put what was prepared in place; the launch right after won't redo it."""
    cfg, s = paths.load_config(), state.load()
    game = need_game(cfg)
    try:
        with session.applied(s) as eff:
            report = compose.deploy_prepared(game, eff, cfg, log)
        compose.mark_fresh(s)
    finally:
        state.save(s)
    launcher.refresh()
    return report


def do_patch(log=print, revert=False):
    cfg = paths.load_config()
    ep = paths.exe_path(need_game(cfg))
    compose.refuse_while_running()
    try:
        log(exepatch.revert(ep) if revert else exepatch.apply(ep))
    except PermissionError:
        raise compose.ComposeError(compose.LOCKED)


def do_install(spec, log=print, enable=True):
    cfg, s = paths.load_config(), state.load()
    was_off = set(s["installed"]) - set(s["enabled"])
    mid = catalog.install(spec, s, cfg)
    enable = enable and mid not in was_off          # updating or reinstalling never switches a disabled mod back on
    if mid not in s["priority"]:
        s["priority"][mid] = state.next_priority(s)
    if enable and mid not in s["enabled"]:
        s["enabled"].append(mid)
    state.save(s)
    log("installed %s %s%s" % (mid, s["installed"][mid]["version"], " (enabled)" if mid in s["enabled"] else ""))
    return mid


def do_install_all(requirements, targets, log=print, enable=()):
    """Install the required catalog mods first (switched on), then the targets, then switch on what was off.
    Stops at the first requirement that fails, so a mod is never installed without what it needs."""
    for n, mid in enumerate(requirements, 1):
        log("installing required mod %s (%d of %d)..." % (mid, n, len(requirements)))
        do_install(mid, log)
        do_set_enabled(mid, True, log)
    for mid in enable:
        do_set_enabled(mid, True, log)
    if len(targets) == 1:
        do_install(targets[0], log)
    elif targets:
        return do_update_all(targets, log)
    return None


def do_install_with_requirements(spec, log=print, enable=True):
    """Command-line install: also fetches whatever the new mod depends on."""
    mid = do_install(spec, log, enable)
    s = state.load()
    manifest = deps.manifest_of(s, mid)
    if enable and deps.requirements(manifest):
        try:
            remote = {m["id"]: m for m in catalog.fetch_catalog()["mods"]}
        except Exception as e:
            remote = {}
            log("catalog not reachable (%s)" % e)
        needed = deps.plan(s, remote, {mid: manifest})
        do_install_all(needed.install, [], log, needed.enable)
        for dep, why in needed.missing:
            log("warning: %s needs %s, which cannot be installed: %s" % (mid, dep, why))
    return mid


def do_update_all(ids, log=print):
    """Update each mod; one failure does not stop the rest. Returns a warning line if some failed, else None."""
    failed = []
    for n, mid in enumerate(ids, 1):
        log("updating %s (%d of %d)..." % (mid, n, len(ids)))
        try:
            do_install(mid, log)
        except Exception as e:
            log("error: could not update %s: %s" % (mid, e))
            failed.append(mid)
    if failed and len(failed) == len(ids):
        raise RuntimeError("no mod could be updated (%s) - see the activity log" % ", ".join(failed))
    if failed:
        return "error: updated %d of %d mods; failed: %s" % (len(ids) - len(failed), len(ids), ", ".join(failed))
    return None


def _remote(cfg, log):
    """{id: catalog entry}, or {} when no catalog can be reached (kept versions still work)."""
    try:
        return {m["id"]: m for m in catalog.fetch_catalog(cfg)["mods"]}
    except Exception as e:
        log("catalog not reachable (%s)" % e)
        return {}


def do_switch(mid, key, log=print, remote=None):
    """Roll a mod back (or forward) to another version."""
    cfg, s = paths.load_config(), state.load()
    if mid not in s["installed"]:
        raise SystemExit("mod %r is not installed" % mid)
    ver = catalog.switch(s, _remote(cfg, log) if remote is None else remote, mid, key, cfg)
    state.save(s)
    held = s["installed"][mid].get("held")
    log("%s is now %s%s" % (mid, ver, " (held: no update alerts until you pick a newer version)" if held else ""))


def do_versions(mid, log=print):
    cfg, s = paths.load_config(), state.load()
    if mid not in s["installed"]:
        raise SystemExit("mod %r is not installed" % mid)
    words = {"current": "in use", "disk": "on this computer", "download": "download", "folder": "working folder"}
    for c in catalog.choices(s, _remote(cfg, log), mid):
        log("  %-12s %s%s" % (c["key"], words[c["where"]], ", latest" if c["latest"] else ""))
    log("switch with:  sgmm use %s <version>" % mid)


def do_set_enabled(mid, on, log=print):
    s = state.load()
    if mid not in s["installed"]:
        raise SystemExit("mod %r is not installed" % mid)
    if on and mid not in s["enabled"]:
        s["enabled"].append(mid)
    if not on and mid in s["enabled"]:
        s["enabled"].remove(mid)
    state.save(s)
    log("%s %s" % (mid, "enabled" if on else "disabled"))


def do_set_option(mid, key, raw, log=print):
    s = state.load()
    spec = state.manifest(s, mid).get("options", {}).get(key)
    if not spec:
        raise SystemExit("mod %s has no option %r" % (mid, key))
    s["options"].setdefault(mid, {})[key] = parse_value(spec, raw)
    state.save(s)
    log("%s.%s = %r" % (mid, key, s["options"][mid][key]))


def do_priority(mid=None, value=None, direction=None, log=print):
    """No args: show the order. value: set a priority number. direction 'up'/'down': move one step."""
    s = state.load()
    if mid:
        if mid not in s["installed"]:
            raise SystemExit("mod %r is not installed" % mid)
        if direction:
            state.move(s, mid, direction)
        elif value is not None:
            s["priority"][mid] = int(value)
        state.save(s)
    log("priority order (highest wins when two mods change the same thing):")
    for m in reversed(state.ranked(s)):
        log("  #%-2d %s%s" % (state.priority(s, m), m, "" if m in s["enabled"] else "  (disabled)"))


def do_add_catalog(url, log=print):
    """Subscribe to another catalog (e.g. a private one). The URL is validated by fetching it first."""
    url = url.strip()
    cfg = paths.load_config()
    cat = catalog._fetch_one(url, cfg.get("auth"))
    extra = [e for e in cfg.get("extra_catalogs", []) if (e if isinstance(e, str) else e["url"]) != url]
    cfg["extra_catalogs"] = extra + [url]
    paths.save_config(cfg)
    log("added catalog with %d mod(s): %s" % (len(cat["mods"]), ", ".join(m["id"] for m in cat["mods"])))


def do_remove_catalog(url, log=print):
    cfg = paths.load_config()
    cfg["extra_catalogs"] = [e for e in cfg.get("extra_catalogs", []) if (e if isinstance(e, str) else e["url"]) != url.strip()]
    paths.save_config(cfg)
    log("catalog removed")


def do_adopt_legacy(log=print):
    game = need_game(paths.load_config())
    p = os.path.join(paths.paks_dir(game), compose.LEGACY_PAK)
    if os.path.isfile(p):
        os.remove(p)
        log("removed %s (the standalone music-manager project's pak)" % compose.LEGACY_PAK)
    else:
        log("no legacy pak present")


def do_uninstall_all(log=print, revert_exe=False):
    cfg, s = paths.load_config(), state.load()
    game = need_game(cfg)
    compose.refuse_while_running()
    compose.remove_deployed(game, s)
    try:
        ue4ss.remove(game, s, log)
    except PermissionError:
        raise compose.ComposeError(compose.LOCKED)
    finally:
        state.save(s)
    log("mod pak and script mods removed from the game folder")
    if revert_exe:
        log("exe: " + exepatch.revert(paths.exe_path(game)))


# ---------------------------------------------------------------- deleting from disk
# What it empties: the mods, their downloads, and everything built from them. The backup of the game exe, settings,
# history, icons and logs stay.
MOD_FOLDERS = (("mods",), ("sessions",), ("build",), ("cache", "downloads"), ("cache", "base"))


def _size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for folder, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(folder, name))
            except OSError:
                pass
    return total


def _deletable(s):
    """The files and folders that deleting from disk removes. Never an author's own working folder (a linked
    install, or one remembered for switching back), wherever it is."""
    linked = [info.get("dir") if info.get("linked") else info.get("link") for info in s["installed"].values()]
    linked = [os.path.normcase(os.path.realpath(f)) for f in linked if f]
    found = []
    for parts in MOD_FOLDERS:
        root = paths.sub(*parts)
        for name in os.listdir(root):
            path = os.path.join(root, name)
            real = os.path.normcase(os.path.realpath(path))
            if not any(f == real or f.startswith(real + os.sep) for f in linked):
                found.append(path)
    return found


def delete_size():
    """Bytes that deleting all mods from disk would free."""
    return sum(_size(p) for p in _deletable(state.load()))


def do_delete_all(log=print, revert_exe=False):
    """Take every mod out of the game, then delete the mods from this computer. Nothing is deleted if the game
    can't be cleared first (it is running, say)."""
    if paths.find_game(paths.load_config()):
        do_uninstall_all(log, revert_exe)
    else:
        compose.refuse_while_running()
        log("Splitgate not found: nothing to take out of the game")
    s = state.load()
    if s.get("session"):
        s["session"]["keep"] = False
        session.end(s, log)
    doomed = _deletable(s)                           # listed now, while the linked folders are still known
    for mid in list(s["installed"]):
        catalog.remove(mid, s)
        state.save(s)
        log("removed %s" % mid)
    s.pop("prepared", None)
    state.save(s)
    left = []
    for path in doomed:
        if not os.path.lexists(path):
            continue                                 # went with its mod
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError:
            left.append(path)
    if left:
        log("error: some files are in use and were left behind: %s" % ", ".join(left))
    else:
        log("All mods deleted from this computer.")


# ---------------------------------------------------------------- launch wrapper
def prepare_launch_option():
    """Install the small launcher if this build uses one here, and return the line to paste into Steam."""
    return launch_plan(install=True)["line"]


def do_launch(cmd, log):
    """Compose + deploy, then run the game command (Steam passes %command%). Always starts the game."""
    launcher.refresh()
    try:
        do_apply(log, reuse_fresh=True)     # right after Meridian's quick restart, the work is already done
    except (Exception, SystemExit):         # nothing about mods may ever stop the game from starting
        log("apply failed, starting the game with whatever is deployed:\n" + traceback.format_exc())
    if not cmd:
        return 0
    # the one-file build points the library search path at its temp folder, and children inherit that: give the
    # game the player's own (PyInstaller's documented advice)
    osdep.reset_dll_search()
    extra = launch_args.collect(state.load(), paths.load_config())[0]
    return subprocess.call(launch_args.extend(cmd, extra), stdin=subprocess.DEVNULL, env=osdep.child_env())


STEAM_PROPERTIES = "steam://gameproperties/%s" % paths.APP_ID
NOTICES = "THIRD_PARTY_NOTICES.txt"
SOURCE = "sgmm-oodle-source.zip"                  # the GPL decoder's source, carried inside the program


def licenses_file():
    """The third-party notices: the complete copy beside the built program if present (on Linux it also lists the
    bundled Ubuntu libraries), else the copy inside the program; from source, the last build's copy. None if none."""
    here = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else None
    for path in ([os.path.join(here, NOTICES)] if here else []) + [compose.resource("licenses", NOTICES)]:
        if os.path.isfile(path):
            return path
    return None


def save_source(dest):
    """Copy the Oodle decoder's source out of the program, to a file or into a folder. Returns the new file's path;
    None if this copy has none (run from source: it is the oodle-native/ folder)."""
    path = compose.resource("licenses", SOURCE)
    if not os.path.isfile(path):
        return None
    if os.path.isdir(dest):
        dest = os.path.join(dest, SOURCE)
    shutil.copyfile(path, dest)
    return dest


def _wrapper_command():
    """What goes before %command% to apply the mods on every Play (pre-quoted)."""
    if launcher.available():
        return '"%s"' % launcher.exe()
    if getattr(sys, "frozen", False):
        return '"%s" launch --' % sys.executable
    entry = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sgmm_entry.py")
    return '"%s" "%s" launch --' % (sys.executable, entry)


def launch_plan(install=False):
    """The Steam launch option for this computer, built on the one the player already has.

    Returns {"line", "mode", "kind", "kept", "unknown"}. mode: "launcher" (the small launcher applies on every Play),
    "wrapper" (this manager does, run from source or without a launcher), or "basic" (Flatpak/Snap Steam: their
    sandbox can't run the manager, so the line has no wrapper; the manager applies whenever something changes and
    the game switches are written into the line). kept: the player's own words the line keeps. unknown: why their
    current option could not be read (None if it was)."""
    cfg = paths.load_config()
    game = paths.find_game(cfg)
    kind = paths.steam_of(game)[1] or ("windows" if osdep.WINDOWS else None)
    existing, unknown = launch_option.current(game) if game else ("", "Splitgate was not found")
    linux = not osdep.WINDOWS
    had_gamemode = linux and launch_option.has_gamemode(existing)
    choice = _bool_setting(cfg.get("gamemode"))
    offered = had_gamemode or osdep.gamemode_available(kind)
    gamemode = choice if offered else None                 # never add it where it can't run
    if osdep.sandboxed_steam(kind):
        switches = launch_args.collect(state.load(), cfg)[0]
        line, mode = launch_option.compose(existing, None, linux, switches, gamemode), "basic"
    else:
        if install and launcher.available():
            launcher.install()
        line = launch_option.compose(existing, _wrapper_command(), linux, gamemode=gamemode)
        mode = "launcher" if launcher.available() else "wrapper"
    kept = launch_option.kept(existing, linux)
    if gamemode is False:
        kept = [w for w in kept if launch_option._base(w.strip("\"'")) != launch_option.GAMEMODE]
    return {"line": line, "mode": mode, "kind": kind, "kept": kept, "unknown": unknown,
            "gamemode": {"offered": bool(offered), "on": launch_option.has_gamemode(line, linux) if linux else False}}


def _bool_setting(value):
    """config values set from the command line arrive as text."""
    if isinstance(value, str):
        return {"true": True, "1": True, "on": True, "yes": True,
                "false": False, "0": False, "off": False, "no": False}.get(value.strip().lower())
    return value if value in (True, False) else None


def set_gamemode(on, log=print):
    """The GameMode checkbox: remember the choice and return the new launch line (to copy into Steam again)."""
    cfg = paths.load_config()
    cfg["gamemode"] = bool(on)
    paths.save_config(cfg)
    line = launch_plan()["line"]
    log("GameMode %s. New Steam launch option (copy it into Splitgate → Properties → Launch Options): %s"
        % ("on" if on else "off", line))
    return line


def launch_plan_note(plan):
    """One or two sentences for the window about what the line does beyond the usual."""
    notes = []
    if plan["kept"]:
        notes.append("Kept your existing options: %s" % " ".join(plan["kept"]))
    elif plan["unknown"]:
        notes.append("Your current launch options could not be read (%s); if you had any, add them back." % plan["unknown"])
    if plan["mode"] == "basic":
        notes.append("%s Steam runs games in a sandbox the Mod Manager can't reach, so your mods are applied "
                     "whenever you change them here, not on every Play. If mods ask for new game switches, copy this "
                     "line again." % osdep.KIND_TEXT.get(plan["kind"], "This"))
    return " ".join(notes)


def steam_launch_option():
    return launch_plan()["line"]


# ---------------------------------------------------------------- argparse
def build_parser():
    ap = argparse.ArgumentParser(prog="sgmm", description="Splitgate Mod Manager %s" % __version__)
    sp = ap.add_subparsers(dest="cmd")
    sp.add_parser("status", help="game, patch and mod status")
    sp.add_parser("gui", help="open the window")
    sp.add_parser("patch", help="disable pak-signature checks in the game exe (reversible)")
    sp.add_parser("unpatch", help="restore the exe patch bytes")
    c = sp.add_parser("catalog", help="list mods in the catalog")
    c.add_argument("--url", help="override the catalog URL for this call")
    i = sp.add_parser("install", help="install a mod (catalog id, package .zip, or unpacked mod folder)")
    i.add_argument("spec")
    i.add_argument("--no-enable", action="store_true")
    r = sp.add_parser("remove", help="uninstall a mod")
    r.add_argument("id")
    for n in ("enable", "disable"):
        sp.add_parser(n).add_argument("id")
    o = sp.add_parser("options", help="show or set a mod's options")
    o.add_argument("id")
    o.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    a = sp.add_parser("apply", help="compose all enabled mods and deploy them to the game")
    a.add_argument("--no-rotate", action="store_true")
    l = sp.add_parser("launch", help="apply, then run the game command (use as the Steam launch option)")
    l.add_argument("rest", nargs=argparse.REMAINDER)
    pr = sp.add_parser("priority", help="show or set mod priority (higher wins)")
    pr.add_argument("id", nargs="?")
    pr.add_argument("value", nargs="?", type=int)
    mv = sp.add_parser("move", help="move a mod up/down one step in the priority order")
    mv.add_argument("id")
    mv.add_argument("direction", choices=["up", "down"])
    ca = sp.add_parser("catalog-add", help="subscribe to an extra catalog URL (e.g. a private one)")
    ca.add_argument("url")
    cr = sp.add_parser("catalog-remove", help="unsubscribe from an extra catalog")
    cr.add_argument("url")
    sp.add_parser("adopt-legacy", help="remove the old standalone music-manager pak")
    u = sp.add_parser("uninstall-all", help="remove the deployed mod pak from the game")
    u.add_argument("--revert-exe", action="store_true")
    cf = sp.add_parser("config", help="show or set configuration")
    cf.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    h = sp.add_parser("history", help="which mod versions were installed, and when")
    h.add_argument("id", nargs="?")
    v = sp.add_parser("versions", help="the versions an installed mod can be switched to")
    v.add_argument("id")
    us = sp.add_parser("use", help="switch an installed mod to another version (roll back or forward)")
    us.add_argument("id")
    us.add_argument("version")
    sp.add_parser("steam-option", help="print the Steam launch option to use")
    li = sp.add_parser("licenses", help="show the third-party software notices (credits and licences)")
    li.add_argument("--source", metavar="FOLDER", help="save the Oodle decoder's (GPL) source code there instead")
    for name, text in (("meridian-prompt", "offer to install the mods a lobby needs"),
                       ("meridian-plan", "write what would be installed"),
                       ("meridian-session", "get them for this lobby only (hot-load, or restart the game)"),
                       ("meridian-keep", "the same, and keep them installed (switched off) afterwards"),
                       ("meridian-install", "older name of meridian-keep"),
                       ("meridian-end-session", "the player left the lobby: drop its mods")):
        sp.add_parser(name, help="(used by Meridian) " + text).add_argument("request")
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    cmd = args.cmd or "gui"
    console = cmd not in ("launch", "gui") and not cmd.startswith("meridian-")
    log = Log(console)
    if osdep.in_wine():
        # under Wine the manager would see Wine's fake C:\ drive, not Steam's library, and could not run the game
        log("This is the Windows build of the Splitgate Mod Manager running under Wine. On Linux, use the Linux "
            "build (SplitgateModManager without .exe), or run it from source: mod-manager/run-linux.sh")
        return 2
    try:
        if cmd == "gui":
            from . import gui
            return gui.main()
        if cmd == "status":
            do_status(log)
        elif cmd == "patch":
            do_patch(log)
        elif cmd == "unpatch":
            do_patch(log, revert=True)
        elif cmd == "catalog":
            cfg = paths.load_config()
            if args.url:
                cfg["catalog_url"] = args.url
            for m in catalog.fetch_catalog(cfg)["mods"]:
                log("%-14s v%-8s %s" % (m["id"], m["version"], m.get("description", "")))
        elif cmd == "install":
            do_install_with_requirements(args.spec, log, not args.no_enable)
        elif cmd == "remove":
            s = state.load()
            catalog.remove(args.id, s)
            state.save(s)
            log("removed %s (run 'sgmm apply' to update the game)" % args.id)
        elif cmd in ("enable", "disable"):
            do_set_enabled(args.id, cmd == "enable", log)
        elif cmd == "options":
            s = state.load()
            for kv in args.set:
                k, _, v = kv.partition("=")
                do_set_option(args.id, k, v, log)
            s = state.load()
            for k, spec in state.manifest(s, args.id).get("options", {}).items():
                log("%-16s = %r   (%s)" % (k, state.option_values(s, args.id)[k], spec.get("help", spec.get("label", ""))))
        elif cmd == "apply":
            do_apply(log, rotate=not args.no_rotate)
        elif cmd == "launch":
            rest = args.rest[1:] if args.rest[:1] == ["--"] else args.rest
            return do_launch(rest, log)
        elif cmd == "priority":
            do_priority(args.id, args.value, None, log)
        elif cmd == "move":
            do_priority(args.id, None, args.direction, log)
        elif cmd == "catalog-add":
            do_add_catalog(args.url, log)
        elif cmd == "catalog-remove":
            do_remove_catalog(args.url, log)
        elif cmd == "adopt-legacy":
            do_adopt_legacy(log)
        elif cmd == "uninstall-all":
            do_uninstall_all(log, args.revert_exe)
        elif cmd == "config":
            cfg = paths.load_config()
            for kv in args.set:
                k, _, v = kv.partition("=")
                if k not in paths.DEFAULT_CONFIG:
                    raise SystemExit("unknown key %r (%s)" % (k, ", ".join(paths.DEFAULT_CONFIG)))
                cfg[k] = (None if v in ("", "null", "none") else json.loads(v) if k == "auth" else
                          _bool_setting(v) if k == "gamemode" else v)
            paths.save_config(cfg)
            log(json.dumps(cfg, indent=2))
        elif cmd == "history":
            found = history.entries(args.id)
            for e in found:
                log("%s  %-20s %s" % (e.get("time", ""), e["id"], history.describe(e)))
            if not found:
                log("no history recorded%s" % (" for %s" % args.id if args.id else ""))
        elif cmd == "versions":
            do_versions(args.id, log)
        elif cmd == "use":
            do_switch(args.id, args.version, log)
        elif cmd.startswith("meridian-"):
            from . import meridian
            run = {"meridian-prompt": meridian.prompt, "meridian-plan": meridian.write_plan,
                   "meridian-session": lambda r, lg: meridian.install(r, lg, keep=False),
                   "meridian-keep": lambda r, lg: meridian.install(r, lg, keep=True),
                   "meridian-install": lambda r, lg: meridian.install(r, lg, keep=True),
                   "meridian-end-session": meridian.end_session}[cmd]
            return run(args.request, log)
        elif cmd == "licenses" and args.source:
            saved = save_source(args.source)
            if not saved:
                log("no source archive in this copy of the manager (from source, see mod-manager/oodle-native)")
                return 1
            log("source code saved: %s" % saved)
        elif cmd == "licenses":
            path = licenses_file()
            if not path:
                log("no notices file in this copy of the manager (a build writes it: python build.py)")
                return 1
            with open(path, encoding="utf-8") as f:
                print(f.read())
            log("(%s)" % path)
        elif cmd == "steam-option":
            plan = launch_plan(install=True)
            log(plan["line"])
            note = launch_plan_note(plan)
            if note:
                log("# " + note)
            if plan["gamemode"]["offered"]:
                on = plan["gamemode"]["on"]
                log("# GameMode is %s (change: sgmm config --set gamemode=%s)" % ("on" if on else "off",
                                                                                 "false" if on else "true"))
    except (compose.ComposeError, paks.SetupError, ValueError, KeyError, RuntimeError, OSError,
            subprocess.SubprocessError) as e:
        log("error: %s" % e)
        Log(False)(traceback.format_exc())  # details go to the log file only
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
