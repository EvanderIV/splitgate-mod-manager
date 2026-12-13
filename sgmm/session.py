"""Lobby sessions (meridian/docs/JOINING.md): mods a lobby needs, active only while the player is in it.

state["session"] = {"started": <time>, "keep": bool, "folder": "<data>/sessions/<n>",
                    "mods": {id: {"version", "dir", "name"}},     downloaded for the session (in "folder")
                    "on": [id, ...]}                               the player's own installed mods, switched on for it

The player's own lists (installed / enabled / priority) are never changed by a session. What gets applied is
`effective(s)`: the player's enabled mods, plus the session's mods on top (a session copy of a mod replaces the
player's copy while the session lasts; session mods rank above the player's own). `applied(s)` gives that view to
compose/scripts and writes back what they record (deployed pak, script folders).

A session ends when Meridian sees the player leave the lobby (`meridian-end-session`), when the game starts in any
way other than a Meridian restart, or after MAX_AGE. With "keep", its downloads move into the normal install,
switched off; the player's own copy of a mod is never replaced.
"""
import contextlib
import os
import shutil
import time

from . import catalog, paths, state

MAX_AGE = 12 * 3600
OVERLAY = ("installed", "enabled", "priority")


def active(s):
    return s.get("session")


def start(s, steps, cfg, keep, log, now=time.time):
    """Begin a session for Meridian plan steps: steps with a catalog record are downloaded into the session folder,
    the others (already installed) are switched on for the session only. Replaces any earlier session."""
    end(s, log)
    folder = paths.sub("sessions", "%d" % int(now() * 1000))
    ses = {"started": now(), "keep": bool(keep), "folder": folder, "mods": {}, "on": []}
    try:
        for step in steps:
            mid = step["id"]
            if step["record"] is None:
                if mid not in ses["on"]:
                    ses["on"].append(mid)
                continue
            log("downloading %s %s for this lobby..." % (mid, step["version"]))
            dest = os.path.join(folder, mid)
            man = catalog.fetch_to(step["entry"], mid, step["record"], dest, cfg)
            ses["mods"][mid] = {"version": man["version"], "dir": dest, "name": man.get("name", mid),
                                # an older version than the catalog's: if kept, hold it there (no update alert)
                                "held": bool(step.get("entry")) and step["entry"].get("version") != man["version"]}
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    s["session"] = ses
    return ses


def effective(s):
    """The state to apply: s itself without a session, otherwise a copy with the session's mods added."""
    ses = s.get("session")
    if not ses:
        return s
    eff = dict(s)
    installed, enabled = dict(s["installed"]), list(s["enabled"])
    prio = dict(s.get("priority", {}))
    top = max([0] + list(prio.values()))
    for mid in list(ses.get("on", [])) + list(ses.get("mods", {})):
        if mid in ses.get("mods", {}):
            m = ses["mods"][mid]
            installed[mid] = {"version": m["version"], "dir": m["dir"], "name": m.get("name", mid), "session": True}
        if mid not in installed:
            continue                                    # the player removed it meanwhile
        if mid not in enabled:
            enabled.append(mid)
        top += 1
        prio[mid] = top
    eff.update(installed=installed, enabled=enabled, priority=prio)
    return eff


@contextlib.contextmanager
def applied(s):
    """with applied(s) as eff: compose.apply(game, eff, ...) - then what apply recorded is copied back into s."""
    eff = effective(s)
    try:
        yield eff
    finally:
        if eff is not s:
            for key, value in eff.items():
                if key not in OVERLAY:
                    s[key] = value


def script_names(s):
    """The UE4SS folder names of the session's script mods (Meridian uninstalls them when the session ends)."""
    ses = s.get("session")
    if not ses:
        return []
    eff = effective(s)
    names = []
    for mid in list(ses.get("on", [])) + list(ses.get("mods", {})):
        if mid in eff["installed"]:
            try:
                ops = state.manifest(eff, mid).get("ops", [])
            except RuntimeError:
                continue
            names += [op["name"] for op in ops if op.get("op") == "lua" and isinstance(op.get("name"), str)]
    return names


def end(s, log=print):
    """End the session (if any). With "keep", the downloads become normal installs, switched off. Returns the
    session that ended, or None."""
    ses = s.pop("session", None)
    if not ses:
        return None
    if ses.get("keep"):
        for mid, m in ses.get("mods", {}).items():
            if mid in s["installed"]:
                log("kept your own %s %s (the lobby's %s was only for the session)"
                    % (mid, s["installed"][mid]["version"], m["version"]))
                continue
            dest = state.mod_dir(mid, m["version"])
            try:
                if os.path.isdir(dest):
                    shutil.rmtree(dest)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.move(m["dir"], dest)
            except OSError as e:
                log("could not keep %s: %s" % (mid, e))
                continue
            s["installed"][mid] = {"version": m["version"], "dir": dest, "name": m.get("name", mid)}
            if m.get("held"):
                s["installed"][mid]["held"] = True
            s.setdefault("priority", {})[mid] = state.next_priority(s)
            log("kept %s %s (switched off)" % (mid, m["version"]))
    folder = ses.get("folder")
    if folder and os.path.normcase(os.path.abspath(folder)).startswith(
            os.path.normcase(os.path.abspath(paths.sub("sessions"))) + os.sep):
        shutil.rmtree(folder, ignore_errors=True)
    log("lobby session ended")
    return ses


def at_launch(s, meridian_restart, log=print):
    """The game is starting. Only Meridian's own restart carries a session into the new run; any other start (the
    player's, or after a crash) ends it. Returns True if it ended one."""
    if s.get("session") and not meridian_restart:
        end(s, log)
        return True
    return False


def expire(s, log=print, now=time.time):
    """Crash safety: a session older than MAX_AGE is ended. Returns True if it ended one."""
    ses = s.get("session")
    if ses and now() - ses.get("started", 0) > MAX_AGE:
        end(s, log)
        return True
    return False
