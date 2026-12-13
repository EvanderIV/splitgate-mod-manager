"""UE4SS, the script loader that runs script mods (Aeros, Meridian, Sabrask), installed by the manager on demand.

The manager carries one tested UE4SS build (sgmm/ue4ss/, laid out like the game's Binaries/Win64 folder):
UE4SS v4.0.0 as verified on Evan's Windows game (aeros/docs/FINDINGS.md, 2026-11-26), with its own example mods
left out (they include a cheat manager and console commands) and the console switched off. Same files on Linux:
the game is the Windows build under Proton, where the launch option's WINEDLLOVERRIDES="dwmapi=n,b" lets Wine load
the proxy dwmapi.dll.

Rules:
- Installed only when an enabled mod needs it (a "lua" op), removed again when none does, and by uninstall-all.
- Never replaces anything the manager didn't put there: a UE4SS the player installed themselves is used as it is,
  and an unknown dwmapi.dll (another proxy) blocks the install with a message.
- What was installed is recorded (state "ue4ss": file -> sha256), so removal deletes exactly those files; a file
  the player changed since (e.g. UE4SS-settings.ini) is kept and named.
"""
import hashlib
import os
import shutil

from . import scripts

VERSION = "4.0.0"
PROXY = "dwmapi.dll"
GENERATED = ("ue4ss/UE4SS.log",)          # written by UE4SS itself; removed with it


class UE4SSError(RuntimeError):
    pass


def bundle_dir():
    from .compose import resource           # compose imports this module
    return resource("ue4ss")


def bundled_files():
    """{relative path with '/': absolute source} of the bundle."""
    root, out = bundle_dir(), {}
    for dp, _dn, fn in os.walk(root):
        for f in fn:
            full = os.path.join(dp, f)
            out[os.path.relpath(full, root).replace(os.sep, "/")] = full
    return out


def available():
    return os.path.isfile(os.path.join(bundle_dir(), PROXY))


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _win64(game):
    return os.path.join(game, scripts.WIN64)


def _target(game, rel):
    return os.path.join(_win64(game), *rel.split("/"))


def status(game, s):
    """'ours' (installed by the manager), 'theirs' (a UE4SS the player installed), 'blocked' (a dwmapi.dll that is
    not UE4SS's), or 'absent'."""
    if s.get("ue4ss", {}).get("files") and os.path.isfile(_target(game, "ue4ss/UE4SS.dll")):
        return "ours"
    if scripts.mods_dir(game) is not None:
        return "theirs"
    if os.path.exists(_target(game, PROXY)):
        return "blocked"
    return "absent"


def describe(game, s):
    return {"ours": "installed by the manager (v%s)" % s.get("ue4ss", {}).get("version", VERSION),
            "theirs": "installed by you (the manager leaves it alone)",
            "blocked": "NOT installed: the game folder has another dwmapi.dll the manager won't replace",
            "absent": "not installed (added automatically when a script mod is enabled)"}[status(game, s)]


def ensure(game, s, log=print):
    """Make UE4SS present for script mods. Returns True if a UE4SS is there afterwards."""
    st = status(game, s)
    if st in ("ours", "theirs"):
        if st == "ours":
            _repair(game, s, log)
        return True
    if st == "blocked":
        log("warning: %s is in the game folder but is not UE4SS, so the manager won't replace it and script mods "
            "can't run. Remove it yourself if you don't need it." % _target(game, PROXY))
        return False
    if not available():
        log("warning: this build of the manager carries no UE4SS, so script mods can't run")
        return False
    files = bundled_files()
    for rel, src in files.items():          # nothing of ours may overwrite a file someone else put there
        dst = _target(game, rel)
        if os.path.exists(dst) and _sha(dst) != _sha(src):     # identical leftovers (an old copy of ours) are fine
            log("warning: %s already exists and is not the manager's: UE4SS was not installed"
                % _target(game, rel))
            return False
    record = {"version": VERSION, "files": {}}
    s["ue4ss"] = record                     # recorded first: an interrupted copy can still be removed
    for rel, src in sorted(files.items(), key=lambda kv: kv[0] == PROXY):     # the proxy last: inert until complete
        dst = _target(game, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst + ".sgmm-tmp")
        os.replace(dst + ".sgmm-tmp", dst)
        record["files"][rel] = _sha(src)
    log("installed UE4SS %s for script mods (%d files; removed again when no script mod is enabled)"
        % (VERSION, len(files)))
    return True


def _repair(game, s, log):
    """Put back bundled files that went missing (e.g. Steam's 'verify files' deletes nothing of ours, but a player
    might); never touches files that exist."""
    files, record = bundled_files(), s["ue4ss"]
    for rel, src in files.items():
        dst = _target(game, rel)
        if rel in record.get("files", {}) and not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            log("  UE4SS: restored missing %s" % rel)


def remove(game, s, log=print):
    """Take out the UE4SS the manager installed (nothing else). Call after the script mods were removed."""
    record = s.get("ue4ss")
    if not record or not game:
        s.pop("ue4ss", None)
        return
    kept = []
    for rel, sha in sorted(record.get("files", {}).items(), key=lambda kv: kv[0] != PROXY):   # the proxy first
        dst = _target(game, rel)
        if not os.path.exists(dst):
            continue
        if _sha(dst) != sha:
            kept.append(rel)
            continue
        os.remove(dst)
    for rel in GENERATED:
        try:
            os.remove(_target(game, rel))
        except FileNotFoundError:
            pass
    # empty folders we created, deepest first (a player's own files keep theirs)
    for dp, _dn, _fn in sorted(os.walk(_target(game, "ue4ss")), key=lambda t: -len(t[0])):
        try:
            os.rmdir(dp)
        except OSError:
            pass
    s.pop("ue4ss", None)
    log("removed UE4SS (no script mod needs it)%s"
        % ("; kept files you changed: %s" % ", ".join(kept) if kept else ""))
