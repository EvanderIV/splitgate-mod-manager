"""Script mods: the "lua" op, deployed into UE4SS's Mods folder (not into the pak).

  {"op": "lua", "name": "Meridian", "from": "lua", "modlist": true}

copies <mod>/lua/* to <UE4SS Mods>/Meridian/. UE4SS itself is put in by ue4ss.py when a script mod needs it (a
UE4SS the player installed is used as it is); if neither is possible, script mods are skipped with a warning
(audio mods are unaffected). Every folder written carries a marker file, and only marked folders are ever replaced
or removed.

"modlist": true also writes sgmm-modlist.txt into that folder: the enabled mods that other players care about
(side "server" or "both"), the mod's options, how to start the manager, and every enabled mod's "cosmetics" (ids it
adds and the base-game fallback to send instead; docs/MOD_FORMAT.md) (used by Meridian, docs in that mod).

Stubs (hot-loading, meridian/docs/RESTART_AND_HOTLOAD.md tier 1): UE4SS only knows the mod folders that exist when
the game starts, and `RestartMod` starts one of those even if it was filled in later (verified 2026-11-28). So
while Meridian is deployed, every other Lua mod the player could need - installed but switched off, or in their
catalogs - gets a placeholder folder whose main.lua is only a comment (UE4SS registers it but doesn't run it: no
enabled.txt). `fill` puts a mod's real files into its stub while the game runs; Meridian then starts it. Stubs
are rebuilt at every apply, at most MAX_STUBS of them.
"""
import json
import os
import re
import shutil
import sys

from . import fingerprint, paths, state

MARKER = ".sgmm"
MODLIST = "sgmm-modlist.txt"
WIN64 = os.path.join("PortalWars", "Binaries", "Win64")
SHARED_SIDES = ("server", "both")
STUB = "stub"                       # first word of a stub's marker file
MAX_STUBS = 256
STUB_LUA = "-- Splitgate Mod Manager: placeholder so a mod can be started without restarting the game. Does nothing.\n"
NAMES_FILE = "script_names.json"    # in the cache: the Lua folder names the catalogs listed last time

_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ID = re.compile(r"^[a-z0-9_-]{1,64}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$")
_COSMETIC = re.compile(r"^[A-Za-z0-9_]{1,64}$")       # a customization id, e.g. Character_MIHO_Base


def mods_dir(game):
    """UE4SS's Mods folder (current and older layouts), or None if UE4SS is not in the game."""
    win64 = os.path.join(game, WIN64)
    for root in (os.path.join(win64, "ue4ss"), win64):
        if os.path.isfile(os.path.join(root, "UE4SS.dll")):
            return os.path.join(root, "Mods")
    return None


def _one_line(text):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()


def manager_command():
    """The argv that starts this manager (a script mod appends its own command to it). Empty on Linux: the game runs
    under Wine there, and starting a native Linux program from Wine's `start` (inside Steam's runtime container)
    is untested (docs/LINUX.md, section 8). Meridian then logs that it can't reach the manager and does nothing."""
    from . import osdep
    if not osdep.WINDOWS:
        return []
    if getattr(sys, "frozen", False):
        windowed = os.path.join(os.path.dirname(sys.executable), "SplitgateModManager.exe")
        return [windowed if os.path.isfile(windowed) else sys.executable]
    windowless = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    entry = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sgmm_entry.py")
    return [windowless if os.path.isfile(windowless) else sys.executable, entry]


def modlist_text(s, for_mod):
    lines = ["sgmm-modlist 1", "\t".join(["manager"] + manager_command())]
    for key, value in sorted(state.option_values(s, for_mod).items()):
        lines.append("option\t%s\t%s" % (_one_line(key), _one_line(value)))
    for mid in sorted(s["enabled"]):
        man = state.manifest(s, mid)
        if man.get("side") not in SHARED_SIDES:
            continue
        version = s["installed"][mid]["version"]
        extra = man.get("meridian") or {}
        since = extra.get("compatible_since") or ""
        incompatible = extra.get("incompatible") or []
        if not (_ID.match(mid) and _VERSION.match(version) and (not since or _VERSION.match(since))
                and all(_ID.match(str(i)) for i in incompatible)):
            raise ValueError("mod %s has an id, version or \"meridian\" entry that cannot be listed" % mid)
        lines.append("\t".join(["mod", mid, version, man["side"], since, "/".join(incompatible),
                                _one_line(man.get("name", mid))[:60]]))
    for mid in sorted(s["enabled"]):        # cosmetic additions (skins at new ids): Meridian sends only the fallback
        man = state.manifest(s, mid)
        for c in man.get("cosmetics") or []:
            if not (isinstance(c, dict) and _COSMETIC.match(str(c.get("id", "")))
                    and _COSMETIC.match(str(c.get("fallback", "")))):
                raise ValueError("mod %s has a \"cosmetics\" entry that cannot be listed" % mid)
            try:
                digest = fingerprint.short(fingerprint.content_hash(man))
            except ValueError:              # a folder without a files list (in development): no fingerprint
                digest = "-"
            lines.append("\t".join(["cosmetic", mid, s["installed"][mid]["version"], digest, c["id"], c["fallback"],
                                    _one_line(c.get("name") or man.get("name", mid))[:60]]))
    if s.get("session"):                    # a lobby session is active: Meridian ends it when the player leaves
        lines.append("session\t%d" % int(s["session"].get("started", 0)))
    return "\n".join(lines) + "\n"


def remove(s):
    """Delete the script folders the manager deployed. Raises PermissionError if the game holds them."""
    for folder in s.get("scripts", []):
        if os.path.isfile(os.path.join(folder, MARKER)):
            shutil.rmtree(folder)
    s["scripts"] = []                       # stubs too: they are rebuilt by the sync that follows


def _source(mid, mdir, op):
    """(name, source folder) of a "lua" op, or ValueError."""
    name = op.get("name", "")
    source = op.get("from", "lua").strip("/")
    if not _NAME.match(name) or ".." in source.split("/") or os.path.isabs(source):
        raise ValueError("%s: bad \"lua\" op (name or from)" % mid)
    folder = os.path.join(mdir, *source.split("/"))
    if not os.path.isdir(folder):
        raise ValueError("%s: script folder %s is missing" % (mid, source))
    return name, folder


def _marker(dest):
    """The first line of our marker in `dest` ("<mod id>" or "stub <mod id>"), or None if the folder isn't ours."""
    try:
        with open(os.path.join(dest, MARKER), encoding="utf-8") as f:
            return f.readline().strip()
    except OSError:
        return None


def _copy_in(dest, mid, folder, op, s):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.copytree(folder, dest, ignore=shutil.ignore_patterns(MARKER, MODLIST))
    with open(os.path.join(dest, MARKER), "w") as f:
        f.write(mid + "\n")
    if op.get("modlist"):
        with open(os.path.join(dest, MODLIST), "w", encoding="utf-8", newline="\n") as f:
            f.write(modlist_text(s, mid))


def sync(game, s, ops, log=print):
    """Make the deployed script mods match `ops` ([(mod id, mod dir, op)]). Returns the names deployed."""
    wanted = {}
    for mid, mdir, op in ops:
        name, folder = _source(mid, mdir, op)
        if name.lower() in wanted:
            raise ValueError("mods %s and %s both ship a script mod called %s" % (wanted[name.lower()][0], mid, name))
        wanted[name.lower()] = (mid, name, folder, op)

    remove(s)
    if not wanted:
        return []
    root = mods_dir(game)
    if root is None:
        log("warning: UE4SS is not installed in the game, so these script mods will NOT run: %s" %
            ", ".join(sorted(w[0] for w in wanted.values())))
        return []
    done = []
    for mid, name, folder, op in wanted.values():
        dest = os.path.join(root, name)
        if os.path.exists(dest) and _marker(dest) is None:
            log("warning: %s already exists and was not put there by the manager; %s was not deployed" % (dest, mid))
            continue
        _copy_in(dest, mid, folder, op, s)
        s.setdefault("scripts", []).append(dest)
        done.append(name)
        log("  %s: script mod %s deployed" % (mid, name))
    if any(op.get("modlist") for mid, name, folder, op in wanted.values() if name in done):
        _make_stubs(root, s, set(wanted), log)
    return done


# ---------------------------------------------------------------- stubs (hot-loading)
def remember_catalog(cat):
    """Keep the Lua folder names a fetched catalog lists ("scripts" in each entry), so apply can make stubs without
    going online. Never raises: stubs are a convenience."""
    try:
        names = []
        for m in cat.get("mods", []):
            mid = m.get("id")
            for name in m.get("scripts") or []:
                if isinstance(mid, str) and _ID.match(mid) and isinstance(name, str) and _NAME.match(name):
                    names.append([mid, name])
        with open(os.path.join(paths.sub("cache"), NAMES_FILE), "w", encoding="utf-8") as f:
            json.dump({"names": names[:4 * MAX_STUBS]}, f)
    except Exception:
        pass


def _catalog_names():
    try:
        with open(os.path.join(paths.sub("cache"), NAMES_FILE), encoding="utf-8") as f:
            names = json.load(f)["names"]
        return [(m, n) for m, n in names if _ID.match(m) and _NAME.match(n)]
    except Exception:
        return []


def stub_candidates(s):
    """[(mod id, folder name)] that should get a stub, installed mods first, then the catalogs'."""
    out = []
    for mid in sorted(s.get("installed", {})):
        for op in state.manifest(s, mid).get("ops", []):
            if op.get("op") == "lua" and _NAME.match(str(op.get("name", ""))):
                out.append((mid, op["name"]))
    return out + _catalog_names()


def _make_stubs(root, s, taken, log):
    made = 0
    for mid, name in stub_candidates(s):
        if made >= MAX_STUBS:
            log("note: more than %d script mods could be hot-loaded; the rest need a restart" % MAX_STUBS)
            break
        if name.lower() in taken:
            continue
        taken.add(name.lower())
        dest = os.path.join(root, name)
        if os.path.exists(dest):                # ours were all removed just before: this one is the player's own
            continue
        _write_stub(dest, mid)
        s.setdefault("scripts", []).append(dest)
        made += 1
    if made:
        log("  %d placeholder folder(s) for hot-loading script mods" % made)


def fill(game, s, mid, mdir, op):
    """Hot-load step 1: put a script mod's files into its stub while the game runs. Returns the folder name UE4SS
    knows it by (Meridian then calls RestartMod on it), or None if there is no stub of ours for it."""
    name, folder = _source(mid, mdir, op)
    root = mods_dir(game)
    dest = root and os.path.join(root, name)
    mark = dest and _marker(dest)
    if not mark or mark.split(" ")[0] != STUB:
        return None
    _copy_in(dest, mid, folder, op, s)
    if dest not in s.setdefault("scripts", []):
        s["scripts"].append(dest)
    return name


def _write_stub(dest, mid):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(os.path.join(dest, "Scripts"))
    with open(os.path.join(dest, "Scripts", "main.lua"), "w", newline="\n") as f:
        f.write(STUB_LUA)
    with open(os.path.join(dest, MARKER), "w") as f:
        f.write("%s %s\n" % (STUB, mid))


def restub(game, s, names):
    """A lobby session ended while the game runs: turn its script folders back into what the player's own setup
    (s, without the session) has there - the player's enabled copy (returned: Meridian must start it again), or a
    stub. Folders that aren't ours are never touched."""
    root = mods_dir(game)
    own = {}
    for mid in s.get("enabled", []):
        if mid in s.get("installed", {}):
            for op in state.manifest(s, mid).get("ops", []):
                if op.get("op") == "lua":
                    own[str(op.get("name", "")).lower()] = (mid, s["installed"][mid]["dir"], op)
    restart = []
    for name in names:
        dest = os.path.join(root, name) if root and _NAME.match(name) else None
        mark = dest and _marker(dest)
        if not mark:
            continue
        if name.lower() in own:
            mid, mdir, op = own[name.lower()]
            _copy_in(dest, mid, _source(mid, mdir, op)[1], op, s)
            restart.append(name)
        else:
            _write_stub(dest, mark.split(" ")[-1])
        if dest not in s.setdefault("scripts", []):
            s["scripts"].append(dest)
    return restart


def running_names(s):
    """The deployed script mods' folder names, stubs left out."""
    return [os.path.basename(f) for f in s.get("scripts", []) if (_marker(f) or STUB).split(" ")[0] != STUB]


def refresh_modlists(s):
    """Rewrite sgmm-modlist.txt in every deployed folder that has one (after a hot-load enabled more mods)."""
    for folder in s.get("scripts", []):
        mid = _marker(folder)
        if mid and mid.split(" ")[0] != STUB and os.path.isfile(os.path.join(folder, MODLIST)):
            with open(os.path.join(folder, MODLIST), "w", encoding="utf-8", newline="\n") as f:
                f.write(modlist_text(s, mid))
