"""Compose every enabled mod into ONE pak and deploy it.

Why one pak: mods often patch the same soundbank (e.g. SB_Announcer). Separate paks would each replace the whole
file and the last one loaded would silently erase the others. Instead each mod ships *operations* (merge a mod bank,
extend game events, add media, overlay files); the manager applies all of them to the player's pristine copy of
each bank and writes the result once.

Operations (mod.json "ops", each optionally guarded by "when"):
  bank_merge   {"bank", "mod_bank"}                     mod objects replace same-ID game events (menu music)
  bank_extend  {"bank", "mod_bank", "map", "drop_play"} append mod actions to existing game events
  bank_media   {"bank", "replace": {source id: "x.wem"}}  swap audio embedded in a game bank (events unchanged)
  media        {"files": ["media/x.wem", ...]}          streamed audio, installed to WwiseAudio/Windows/
  overlay      {"from": "overlay"}                      files copied into the pak at their game-relative path
  movie        {"replaces", "file"}                     plays the mod's .mp4 instead of one of the game's startup movies
  registry     {"assets": [{"clone", "package", "asset", "tags", "display_name", "bundles"}]}
                                                        entries added to the player's own AssetRegistry.bin (new skins)
  lua          {"name", "from", "modlist"}              script mod for UE4SS; not part of the pak (see scripts.py)
`bank` is relative to PortalWars/Content/WwiseAudio/ (e.g. "Windows/SB_Lobby.bnk"). Pass 1 applies every mod's
bank_merge, pass 2 every bank_extend, pass 3 every bank_media. Two mods replacing the same game event or the same
embedded sound, or shipping the same file, conflict.
"""
import fnmatch
import hashlib
import math
import os
import re
import shutil
import subprocess
import sys
import time

from . import assetregistry, deps, exepatch, fingerprint, hirc, iostore, osdep, paks, paths, savegame, scripts, state, ue4ss

PAK_NAME = "pakchunk99-SGMM-WindowsNoEditor_P.pak"
LEGACY_PAK = "pakchunk99-WindowsNoEditor_P.pak"   # written by the standalone music-manager project
WWISE = "PortalWars/Content/WwiseAudio/"
GAME_INI = "PortalWars/Config/DefaultGame.ini"    # lists the startup movies
MOVIES = ("PortalWars", "Content", "Movies")      # where the game plays them from (loose files, never from a pak)
NO_WINDOW = osdep.NO_WINDOW


class ComposeError(RuntimeError):
    pass


def resource(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    if hasattr(sys, "_MEIPASS"):
        base = os.path.join(base, "sgmm")
    return os.path.join(base, *parts)


def when_ok(when, opts):
    """when: {"option": name, "min": a, "max": b, "eq": v} or a list of those (all must hold)."""
    for w in ([] if when is None else when if isinstance(when, list) else [when]):
        v = opts.get(w["option"])
        if "eq" in w and v != w["eq"]:
            return False
        if "min" in w and (v is None or v < w["min"]):
            return False
        if "max" in w and (v is None or v > w["max"]):
            return False
    return True


def active_ops(s):
    """[(mod_id, mod_dir, op)] for every enabled mod, lowest priority first, with slot arbitration applied.

    An op may declare "slot": "music.lobby". When several enabled mods have an active op in the same slot, only the
    highest-priority mod keeps its ops for that slot (the others are skipped entirely); slots nobody overrides keep
    coming from the lower-priority mods. Ops without a slot always apply. Returns (ops, overridden) where overridden
    is [(slot, losing_mod, winning_mod)].
    """
    out = []
    for mid in state.ranked(s, s["enabled"]):
        if mid not in s["installed"]:
            raise ComposeError("mod %r is enabled but not installed" % mid)
        man, opts = state.manifest(s, mid), state.option_values(s, mid)
        for op in man.get("ops", []):
            if when_ok(op.get("when"), opts):
                out.append((mid, s["installed"][mid]["dir"], op))
    winner = {}
    for mid, _d, op in out:                      # ascending priority: the last claimant wins
        if op.get("slot"):
            winner[op["slot"]] = mid
    kept, over = [], set()
    for mid, d, op in out:
        slot = op.get("slot")
        if slot and winner[slot] != mid:
            over.add((slot, mid, winner[slot]))
        else:
            kept.append((mid, d, op))
    return kept, sorted(over)


def check_mods(s):
    ids = set(s["enabled"])
    for mid in sorted(ids):
        man = state.manifest(s, mid)
        for c in man.get("conflicts", []):
            if c in ids:
                raise ComposeError("%s conflicts with %s; disable one of them" % (mid, c))
        for dep, minimum in deps.requirements(man):
            if dep not in ids:
                raise ComposeError("%s requires mod %s to be enabled" % (mid, dep))
            if dep in s["installed"] and deps.too_old(s["installed"][dep]["version"], minimum):
                raise ComposeError("%s requires %s version %s or newer" % (mid, dep, minimum))


BANK_OPS = ("bank_merge", "bank_extend", "bank_media")     # the operations that rewrite a game soundbank


def _read(mod_dir, rel):
    return open(os.path.join(mod_dir, *rel.split("/")), "rb").read()


def _mod_bank(s, mid, mod_dir, op):
    """An op's mod bank, with the volume the player chose applied ("gain": {"option": name}: 1.0 = as authored)."""
    data = _read(mod_dir, op["mod_bank"])
    gain = op.get("gain")
    if not gain:
        return data
    factor = float(state.option_values(s, mid).get(gain["option"], 1.0))
    # amplitude multiplier -> decibels; zero (or less) means silent, which Wwise treats -96 dB as
    db = 20 * math.log10(factor) if factor > 0 else -96.0
    return hirc.adjust_volume(data, round(max(-96.0, db), 3))


def _media_replacements(ops):
    """{bank: {source id: (mod id, mod folder, wem path)}} of every bank_media op."""
    out = {}
    for mid, mdir, op in ops:
        if op["op"] != "bank_media":
            continue
        found = out.setdefault(op["bank"], {})
        for key, rel in op["replace"].items():
            sid = int(key)
            if sid in found and found[sid][0] != mid:
                raise ComposeError("mods %s and %s both replace sound %d in %s" % (found[sid][0], mid, sid, op["bank"]))
            parts = str(rel).replace("\\", "/").split("/")
            if os.path.isabs(str(rel)) or ".." in parts or ":" in parts[0]:
                raise ComposeError("%s: unsafe media path %r" % (mid, rel))
            found[sid] = (mid, mdir, "/".join(parts))
    return out


REGISTRY = "PortalWars/AssetRegistry.bin"
_REG_PACKAGE = re.compile(r"^/Game/[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)+$")
_REG_SOFT_PATH = re.compile(r"^/Game/[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)+(\.[A-Za-z0-9_-]+)?$")
_REG_NAME = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _registry_entries(ops):
    """[(mod id, entry)] of every `registry` op, checked: game paths only, plain names, short tag values, and no two
    mods adding the same package. An entry: {"clone": template package, "package": new package, "asset": its name,
    "tags": {key: value}, "display_name": text, "bundles": {old soft path: new soft path}}."""
    out, owner = [], {}
    for mid, _d, op in ops:
        if op["op"] != "registry":
            continue
        assets = op.get("assets")
        if not isinstance(assets, list) or not assets:
            raise ComposeError("%s: a registry op needs a list of assets" % mid)
        for e in assets:
            if not isinstance(e, dict):
                raise ComposeError("%s: bad registry entry" % mid)
            pkg, tmpl, name = e.get("package"), e.get("clone"), e.get("asset")
            if not all(isinstance(x, str) for x in (pkg, tmpl, name)) or not (
                    _REG_PACKAGE.match(pkg) and _REG_PACKAGE.match(tmpl) and _REG_NAME.match(name)):
                raise ComposeError("%s: registry entry %r: package, clone and asset must be plain /Game/ paths and names"
                                   % (mid, pkg))
            tags, bundles = e.get("tags") or {}, e.get("bundles") or {}
            if not isinstance(tags, dict) or not all(isinstance(k, str) and _REG_NAME.match(k) and isinstance(v, str)
                                                     and len(v) <= 512 for k, v in tags.items()):
                raise ComposeError("%s: registry entry %s: bad tags" % (mid, pkg))
            if not isinstance(bundles, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                        and _REG_SOFT_PATH.match(k) and _REG_SOFT_PATH.match(v)
                                                        for k, v in bundles.items()):
                raise ComposeError("%s: registry entry %s: bad bundles" % (mid, pkg))
            display = e.get("display_name")
            if display is not None and (not isinstance(display, str) or not 0 < len(display) <= 64):
                raise ComposeError("%s: registry entry %s: bad display_name" % (mid, pkg))
            key = pkg.lower()
            if key in owner:
                raise ComposeError("mods %s and %s both add %s to the asset registry" % (owner[key], mid, pkg))
            owner[key] = mid
            out.append((mid, e))
    return out


def patch_registry(data, entries, log=print):
    """The game's AssetRegistry.bin (bytes) with every entry added as a clone of its template (assetregistry.py).
    Refuses a registry this reader can't write back byte for byte, and checks the result by reading it again.
    Clones keep only the template's first chunk id (UE4SS 4.0 crashed loading an asset that listed 8; chunk ids only
    steer chunked installs, sg2-skins/docs/CONTENT_ADDITION.md) and get their bundle paths renamed (the game loads a
    skin's blueprint through its "Inventory" bundle, so a clone that still named the template's loaded the template's)."""
    try:
        reg = assetregistry.Registry.parse(data)
        if reg.serialize() != data:
            raise assetregistry.RegistryError("it does not read back byte for byte")
    except assetregistry.RegistryError as e:
        raise ComposeError("this game's asset registry can't be edited safely (%s), so skin mods can't be added" % e)
    before = len(reg.assets)
    for mid, e in entries:
        if reg.find(e["package"]):
            raise ComposeError("%s: %s is already in the game's asset registry" % (mid, e["package"]))
        tags = dict(e.get("tags") or {})
        if e.get("display_name"):
            tags["DisplayName"] = assetregistry.invtext(e["display_name"])
        try:
            a = reg.clone_asset(e["clone"], e["package"], e["asset"], tags)
        except assetregistry.RegistryError as x:
            raise ComposeError("%s: %s" % (mid, x))
        a.chunk_ids = a.chunk_ids[:1]
        renames, used = e.get("bundles") or {}, set()

        def renamed(f):
            text = reg.names[f[0]] if f[1] is None else None
            if text in renames:
                used.add(text)
                return reg.fname(renames[text])
            return f
        a.bundles = [(b, [(renamed(f), s) for f, s in items]) for b, items in a.bundles]
        if set(renames) - used:
            raise ComposeError("%s: %s's template has no bundle entry %s" % (mid, e["package"],
                                                                              ", ".join(sorted(set(renames) - used))))
        log("  %s: asset registry + %s" % (mid, e["package"]))
    out = reg.serialize()
    check = assetregistry.Registry.parse(out)
    if len(check.assets) != before + len(entries) or any(check.find(e["package"]) is None for _m, e in entries):
        raise ComposeError("internal error: the patched asset registry does not read back")
    return out


def compose(game, s, cfg=None, log=print, rotate=True, base_provider=None):
    """Build the combined pak. Returns (pak_path or None, report dict). Does not touch the game folder."""
    cfg = cfg or paths.load_config()
    check_mods(s)
    ops, overridden = active_ops(s)
    # script mods and container mods are not part of the composed pak (lua -> scripts.py; container -> siblings)
    ops = [o for o in ops if o[2]["op"] not in ("lua", "container")]
    for slot, loser, win in overridden:
        log("  slot %s: %s overrides %s" % (slot, win, loser))
    report = {"mods": state.ranked(s, s["enabled"]), "banks": [], "media": 0, "overlay": 0, "rotation": [],
              "overridden": overridden, "replaced_media": 0}
    stage = os.path.join(paths.sub("build"), "stage")
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    if not ops:
        return None, report
    os.makedirs(stage)

    need = sorted({op["bank"] for _, _, op in ops if op["op"] in BANK_OPS})
    movies = movie_files(s)
    reg_entries = _registry_entries(ops)
    wanted = [WWISE + b for b in need] + ([GAME_INI] if movies else []) + ([REGISTRY] if reg_entries else [])
    base = (base_provider or (lambda rels: paks.ensure_base(game, rels, cfg, log)))(wanted)
    banks = {b: open(base[WWISE + b], "rb").read() for b in need}
    replaced = {}
    owner = {}

    for mid, mdir, op in ops:                      # pass 1: merges
        if op["op"] != "bank_merge":
            continue
        new, rep = hirc.merge(banks[op["bank"]], _mod_bank(s, mid, mdir, op))
        for ev in rep:
            if (op["bank"], ev) in replaced and replaced[(op["bank"], ev)] != mid:
                raise ComposeError("mods %s and %s both replace game event %d in %s"
                                   % (replaced[(op["bank"], ev)], mid, ev, op["bank"]))
            replaced[(op["bank"], ev)] = mid
        banks[op["bank"]] = new
    for mid, mdir, op in ops:                      # pass 2: extends
        if op["op"] != "bank_extend":
            continue
        new, n_add, n_ev = hirc.extend(banks[op["bank"]], _mod_bank(s, mid, mdir, op), op.get("map", {}),
                                       tuple(op.get("drop_play", ())))
        banks[op["bank"]] = new
        log("  %s: %s +%d objects, %d events extended" % (mid, op["bank"], n_add, n_ev))
    for bank, found in _media_replacements(ops).items():      # pass 3: embedded media, one rebuild per bank
        wems = {sid: _read(mdir, rel) for sid, (_mid, mdir, rel) in found.items()}
        banks[bank] = hirc.replace_media(banks[bank], wems)
        report["replaced_media"] += len(wems)
        log("  %s: %s %d embedded sounds replaced" % (", ".join(sorted({v[0] for v in found.values()})), bank,
                                                      len(wems)))

    for b, data in banks.items():
        if hirc.validate_order(data):
            raise ComposeError("internal error: %s has events referencing later/missing actions" % b)
        if rotate and any(state.manifest(s, m).get("launch", {}).get("rotate_playlists") for m in s["enabled"]):
            data, rep = hirc.rotate_playlists(data, s["rotation"])
            report["rotation"] += [(b, r[0], r[1]) for r in rep]
        dst = os.path.join(stage, *(WWISE + b).split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, "wb").write(data)
        report["banks"].append(b)

    placed = {}
    for mid, mdir, op in ops:                      # media + overlay files
        if op["op"] == "media":
            for pat in op["files"]:
                hits = [f for f in _walk(mdir) if fnmatch.fnmatch(f, pat)]
                if not hits:
                    raise ComposeError("%s: media pattern %s matched nothing" % (mid, pat))
                for rel in hits:
                    _place(placed, mid, WWISE + "Windows/" + os.path.basename(rel), os.path.join(mdir, *rel.split("/")), stage)
                    report["media"] += 1
        elif op["op"] == "overlay":
            root = op.get("from", "overlay").strip("/")
            for rel in _walk(os.path.join(mdir, *root.split("/"))):
                _place(placed, mid, rel, os.path.join(mdir, *root.split("/"), *rel.split("/")), stage)
                report["overlay"] += 1
        elif op["op"] not in BANK_OPS + ("movie", "registry"):
            raise ComposeError("%s: unknown op %r" % (mid, op["op"]))

    if reg_entries:                                # new assets (skins) listed in the player's own registry
        if REGISTRY.lower() in placed:
            raise ComposeError("mod %s ships its own AssetRegistry.bin, which can't be combined with a registry op"
                               % placed[REGISTRY.lower()])
        dst = os.path.join(stage, *REGISTRY.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, "wb").write(patch_registry(open(base[REGISTRY], "rb").read(), reg_entries, log))
        report["registry"] = len(reg_entries)

    if movies:                                     # point the game's startup movie list at the mods' files
        if GAME_INI.lower() in placed:
            raise ComposeError("mod %s ships its own DefaultGame.ini, which can't be combined with a movie mod"
                               % placed[GAME_INI.lower()])
        dst = os.path.join(stage, *GAME_INI.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        data = open(base[GAME_INI], "rb").read()
        for name, (mid, movie, _src) in sorted(movies.items()):
            data = _swap_movie(data, mid, movie, os.path.splitext(name)[0])
            log("  %s: startup movie %s replaced" % (mid, movie))
        open(dst, "wb").write(data)

    pak = os.path.join(paths.sub("build"), PAK_NAME)
    if os.path.exists(pak):
        os.remove(pak)
    subprocess.run([repak(), "pack", "--version", "V11", "--mount-point", "../../../", "-q",
                    stage, pak], check=True, creationflags=NO_WINDOW, env=osdep.child_env(),
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return pak, report


def repak():
    """The bundled repak for this system (bin/repak.exe on Windows, bin/repak on Linux)."""
    path = resource("bin", osdep.program("repak"))
    if not os.path.isfile(path):
        raise ComposeError("this build has no %s for %s (see sgmm/bin/README.md)" % (os.path.basename(path), osdep.system()))
    return osdep.make_executable(path)


def _walk(root):
    for dp, _dn, fn in os.walk(root):
        for f in fn:
            yield os.path.relpath(os.path.join(dp, f), root).replace("\\", "/")


def _place(placed, mid, rel, src, stage):
    key = rel.lower()
    if key in placed and placed[key] != mid:
        raise ComposeError("mods %s and %s both ship %s" % (placed[key], mid, rel))
    placed[key] = mid
    dst = os.path.join(stage, *rel.split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


# ---------------------------------------------------------------- deploy
def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def legacy_present(game):
    return os.path.isfile(os.path.join(paths.paks_dir(game), LEGACY_PAK))


def deployed_path(game):
    return os.path.join(paths.paks_dir(game), PAK_NAME)


LOCKED = ("Windows would not let the manager change the game's files. Close Splitgate completely, then try again."
          if osdep.WINDOWS else
          "Splitgate is running, so the manager won't change its files. Close Splitgate completely, then try again.")


def refuse_while_running():
    """Linux does not lock a running game's files (Windows does, which gives LOCKED there), so a pak or the exe
    could be swapped under the running game: check first."""
    if not osdep.WINDOWS and osdep.game_running():
        raise ComposeError(LOCKED)


def remove_deployed(game, s):
    p = deployed_path(game)
    try:
        if os.path.exists(p):
            os.remove(p)
        _remove_containers(game, s)
        _remove_movies(game, s)
        scripts.remove(s)
    except PermissionError:
        raise ComposeError(LOCKED)
    s["deployed"] = {}


# ---------------------------------------------------------------- movie mods (a new loose file + the game's movie list)
def movie_files(s):
    """{filename in Content/Movies: (mod id, replaced movie, source path)} for every active `movie` op. The file gets
    its own SGMM_ name, so the game's movies are never touched; compose points the startup movie list at it. Raises on
    two mods replacing the same movie (give both ops the same slot, e.g. "movie.intro", to let priority decide)."""
    files, owner = {}, {}
    for mid, mdir, op in active_ops(s)[0]:
        if op["op"] != "movie":
            continue
        movie, rel = str(op.get("replaces", "")), str(op.get("file", "")).replace("\\", "/")
        if not re.fullmatch(r"[A-Za-z0-9_]+", movie):
            raise ComposeError("%s: bad movie name %r" % (mid, movie))
        parts = rel.split("/")
        if not rel.lower().endswith(".mp4") or os.path.isabs(rel) or ".." in parts or ":" in rel:
            raise ComposeError("%s: unsafe or non-mp4 movie path %r" % (mid, rel))
        src = os.path.join(mdir, *parts)
        if not os.path.isfile(src):
            raise ComposeError("%s: movie file %s is missing" % (mid, rel))
        if movie.lower() in owner:
            raise ComposeError("mods %s and %s both replace the %s movie" % (owner[movie.lower()], mid, movie))
        owner[movie.lower()] = mid
        files["SGMM_%s_%s.mp4" % (mid, movie)] = (mid, movie, src)
    return files


def _swap_movie(ini, mid, movie, new):
    """The game's DefaultGame.ini with the startup movie `movie` renamed to `new`; every other byte is kept."""
    line = rb"(?m)^(\+StartupMovies=)" + re.escape(movie.encode()) + rb"(?=\r?$)"
    out, n = re.subn(line, lambda m: m.group(1) + new.encode(), ini)
    if not n:
        raise ComposeError("%s: %s is not one of the game's startup movies" % (mid, movie))
    return out


def movies_dir(game):
    return os.path.join(game, *MOVIES)


def _remove_movies(game, s):
    """Remove exactly the movie files this manager added (tracked in state)."""
    for name in (s.get("deployed") or {}).get("movies", []):
        f = os.path.join(movies_dir(game), name)
        if os.path.exists(f):
            os.remove(f)
    if s.get("deployed"):
        s["deployed"].pop("movies", None)


def deploy_movies(game, s, log=print):
    """Make the added movie files match the active `movie` ops. Never overwrites a file the manager did not add.
    Tracks them in state["deployed"]["movies"]. Returns the filenames."""
    desired = movie_files(s)
    prev = set((s.get("deployed") or {}).get("movies", []))
    folder = movies_dir(game)
    try:
        for name in prev - set(desired):
            f = os.path.join(folder, name)
            if os.path.exists(f):
                os.remove(f)
        for name in sorted(desired):
            dst = os.path.join(folder, name)
            if os.path.exists(dst) and name not in prev:
                raise ComposeError("a file named %s is already in the game's Movies folder; refusing to overwrite it"
                                   % name)
            os.makedirs(folder, exist_ok=True)
            _deploy(desired[name][2], dst)
    except PermissionError:
        raise ComposeError(LOCKED)
    s.setdefault("deployed", {})
    if desired:
        s["deployed"]["movies"] = sorted(desired)
        log("added %d movie file(s): %s" % (len(desired), ", ".join(sorted(desired))))
    else:
        s["deployed"].pop("movies", None)
    return sorted(desired)


# ---------------------------------------------------------------- container mods (sibling IoStore .utoc/.ucas/.pak)
def container_files(s):
    """{filename: (mod_id, source_path)} for every enabled `container` op. A container mod ships finished IoStore
    containers (built with retoc; see sg2-skins) in a folder (default "containers/"): the files are copied into the
    game's Paks folder as-is, so their names set their mount priority (e.g. pakchunk100-Ã¢â‚¬Â¦_P.utoc). Raises on two mods
    shipping the same filename, or two mods overriding the same game asset (read from the containers' own file lists:
    otherwise whichever file name loads last silently wins). Two copies with the same chunk hash are the same bytes and
    are allowed (character containers all carry the base game's skeletons, unmodified). Containers the manager can't
    read are not checked."""
    files, owner, assets = {}, {}, {}
    for mid, mdir, op in active_ops(s)[0]:
        if op["op"] != "container":
            continue
        root = op.get("from", "containers").strip("/")
        base = os.path.join(mdir, *root.split("/"))
        for rel in _walk(base):
            name = os.path.basename(rel)
            key = name.lower()
            if key in owner and owner[key] != mid:
                raise ComposeError("mods %s and %s both ship a container file named %s" % (owner[key], mid, name))
            owner[key] = mid
            files[name] = (mid, os.path.join(base, *rel.split("/")))
            if key.endswith(".utoc"):
                try:
                    listed = iostore.asset_hashes(files[name][1]) or {}
                except (OSError, ValueError):
                    try:                                       # no hashes: every overlap is a conflict, as before
                        listed = {a: None for a in iostore.assets(files[name][1]) or []}
                    except (OSError, ValueError):
                        listed = {}
                for asset, digest in listed.items():
                    other, other_digest = assets.setdefault(asset.lower(), (mid, digest))
                    if other != mid and (digest is None or digest != other_digest):
                        raise ComposeError("mods %s and %s both replace the game asset %s; enable only one of them "
                                           "(or give both the same slot so priority decides)"
                                           % (other, mid, asset.split("PortalWars/", 1)[-1]))
    return files


def _remove_containers(game, s):
    """Remove exactly the container files this manager deployed (tracked in state)."""
    paks = paths.paks_dir(game)
    for name in (s.get("deployed") or {}).get("containers", []):
        f = os.path.join(paks, name)
        if os.path.exists(f):
            os.remove(f)
    if s.get("deployed"):
        s["deployed"].pop("containers", None)


def deploy_containers(game, s, log=print):
    """Reconcile the deployed container files to match the enabled `container` ops: remove ours that are no longer
    wanted, copy in the current ones. Never overwrites a file the manager did not deploy. Tracks them in
    state["deployed"]["containers"]. Returns the deployed filenames."""
    paks = paths.paks_dir(game)
    desired = container_files(s)
    prev = set((s.get("deployed") or {}).get("containers", []))
    try:
        for name in prev - set(desired):                       # ours, no longer wanted
            f = os.path.join(paks, name)
            if os.path.exists(f):
                os.remove(f)
        deployed = []
        for name in sorted(desired):
            dst = os.path.join(paks, name)
            if os.path.exists(dst) and name not in prev:
                raise ComposeError("a file named %s is already in the game's Paks folder; refusing to overwrite it "
                                   "(rename the mod's container)" % name)
            _deploy(desired[name][1], dst)
            deployed.append(name)
    except PermissionError:
        raise ComposeError(LOCKED)
    s.setdefault("deployed", {})
    if deployed:
        s["deployed"]["containers"] = deployed
    else:
        s["deployed"].pop("containers", None)
    if deployed:
        log("deployed %d container file(s): %s" % (len(deployed), ", ".join(deployed)))
    return deployed


def _remove_pak(game, s):
    """Remove only the composed pak (keep any deployed containers)."""
    p = deployed_path(game)
    try:
        if os.path.exists(p):
            os.remove(p)
    except PermissionError:
        raise ComposeError(LOCKED)
    for k in ("pak", "sha256", "fingerprint", "size", "inputs", "fresh_until"):
        (s.get("deployed") or {}).pop(k, None)


def _sync_scripts(game, s, ops, log):
    """Script mods in, and UE4SS with them when one is needed (removed again when none is)."""
    try:
        if ops:
            ue4ss.ensure(game, s, log)          # if it can't, sync warns that the script mods won't run
        done = scripts.sync(game, s, ops, log)
        if not ops:
            ue4ss.remove(game, s, log)
        return done
    except PermissionError:
        raise ComposeError(LOCKED)


def _deploy(src, dst):
    """Copy next to the destination, then swap in one step, so an interrupted apply never leaves half a pak."""
    tmp = dst + ".tmp"                      # not *.pak: the game ignores it
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    except PermissionError:
        raise ComposeError(LOCKED)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def inputs_key(game, s):
    """What the deployed pak and script mods are built from: every enabled mod's manifest (which pins its files by
    SHA-256), options and rank, the game build and this manager's version. The playlist rotation is left out on
    purpose: it changes the pak on every apply without anything the player chose changing."""
    from . import __version__
    mods = []
    for mid in state.ranked(s, [m for m in s["enabled"] if m in s["installed"]]):
        man = hashlib.sha256(fingerprint.canonical(state.manifest(s, mid))).hexdigest()
        mods.append([mid, man, state.option_values(s, mid)])
    parts = {"manager": __version__, "game": paks.fingerprint(game), "mods": mods}
    return hashlib.sha256(fingerprint.canonical(parts)).hexdigest()


FRESH_SECONDS = 300


def mark_fresh(s, seconds=FRESH_SECONDS):
    """Say that what is deployed was applied just now on purpose (Meridian's quick restart applies BEFORE the game
    starts again): the next apply with reuse_fresh=True, i.e. the Steam launch that follows, skips the work once."""
    if s.get("deployed"):
        s["deployed"]["fresh_until"] = time.time() + seconds


def fresh_pending(s):
    """Was the deployed set marked fresh moments ago (i.e. is this launch Meridian's restart)?"""
    return (s.get("deployed") or {}).get("fresh_until", 0) > time.time()


def _still_fresh(game, s, key):
    dep = s.get("deployed") or {}
    dst = deployed_path(game)
    paks_dir = paths.paks_dir(game)
    return (dep.get("inputs") == key and dep.get("fresh_until", 0) > time.time() and os.path.isfile(dst)
            and os.path.getsize(dst) == dep.get("size") and all(os.path.isdir(f) for f in s.get("scripts", []))
            and all(os.path.exists(os.path.join(paks_dir, c)) for c in dep.get("containers", []))
            and all(os.path.exists(os.path.join(movies_dir(game), m)) for m in dep.get("movies", [])))


def _pak_checks(game, s, may_remove=True):
    """Refuse to build a pak the game can't use. may_remove=False while the game runs (prepare): only refuse."""
    if legacy_present(game):
        raise ComposeError("The old standalone music pak is still installed, so applying now would double up the music. "
                           "Click the orange Ã¢â‚¬Å“Remove itÃ¢â‚¬Â button at the top (or run 'sgmm adopt-legacy'), then apply again. "
                           "Also change the Steam launch option to the manager's, or the old launcher will bring that pak back.")
    # container mods also need the patch: their companion .pak is unsigned, so the game rejects it unpatched
    needs_unsigned = (any("unsigned-paks" in state.manifest(s, m).get("requires", []) for m in s["enabled"])
                      or any(op["op"] in ("container", "movie") for _m, _d, op in active_ops(s)[0]))
    if needs_unsigned and exepatch.state(paths.exe_path(game)) != "patched":
        # a game update or Steam file verification undoes the patch; an unsigned pak left behind could stop the game
        if may_remove:
            remove_deployed(game, s)
        raise ComposeError("mods need the pak-signature patch: click Ã¢â‚¬Å“Enable mod supportÃ¢â‚¬Â (or run 'sgmm patch')")


def prepared_path():
    return os.path.join(paths.sub("build"), "prepared.pak")


def prepare(game, s, cfg=None, log=print, rotate=True):
    """Meridian's quick restart, step 1: compose the next pak NOW, while the game still runs, without touching the
    game folder (the result waits in the manager's data folder). deploy_prepared puts it in place once the game
    has quit, which then takes a file copy instead of a whole compose. Returns the compose report."""
    cfg = cfg or paths.load_config()
    ops = active_ops(s)[0]
    pak, report = None, {"mods": state.ranked(s, s["enabled"]), "banks": [], "media": 0, "overlay": 0,
                         "rotation": [], "overridden": []}
    if any(o[2]["op"] != "lua" for o in ops):
        _pak_checks(game, s, may_remove=False)
        pak, report = compose(game, s, cfg, log, rotate)
    elif ops:
        check_mods(s)
    staged = prepared_path()
    if os.path.exists(staged):
        os.remove(staged)
    if pak:
        os.replace(pak, staged)
        shutil.rmtree(os.path.join(paths.sub("build"), "stage"), ignore_errors=True)
    s["prepared"] = {"pak": staged if pak else None, "inputs": inputs_key(game, s), "at": time.time()}
    log("prepared the mods for the restart%s" % (" (%.1f MB pak)" % (os.path.getsize(staged) / 1e6) if pak else ""))
    return report


def deploy_prepared(game, s, cfg=None, log=print):
    """Meridian's quick restart, step 2 (the game has quit): put the prepared pak in place and sync the script mods.
    If nothing was prepared, or anything changed since (another mod, an option, the game build), a normal apply
    runs instead, so the result is always what apply would give."""
    p = s.pop("prepared", None)
    staged = p and p.get("pak")
    if not p or p.get("inputs") != inputs_key(game, s) or (staged and not os.path.isfile(staged)):
        if staged and os.path.isfile(staged):
            os.remove(staged)
        log("nothing usable was prepared: applying normally")
        return apply(game, s, cfg, log)
    script_ops = [o for o in active_ops(s)[0] if o[2]["op"] == "lua"]
    if not staged:
        _remove_pak(game, s)                                   # containers are reconciled below
        report = {"mods": state.ranked(s, s["enabled"]), "banks": [], "media": 0, "overlay": 0, "rotation": [],
                  "overridden": []}
    else:
        _pak_checks(game, s)                                    # the exe could have changed while we waited
        dst = deployed_path(game)
        _deploy(staged, dst)
        os.remove(staged)
        s.setdefault("deployed", {}).update(pak=dst, sha256=_sha(dst), fingerprint=paks.fingerprint(game),
                                            size=os.path.getsize(dst), inputs=p["inputs"])
        log("deployed the prepared %s (%.1f MB)" % (PAK_NAME, os.path.getsize(dst) / 1e6))
        report = {"mods": state.ranked(s, s["enabled"]), "banks": [], "media": 0, "overlay": 0, "rotation": [],
                  "overridden": [], "prepared": True}
    report["containers"] = deploy_containers(game, s, log)
    report["movies"] = deploy_movies(game, s, log)
    report["scripts"] = _sync_scripts(game, s, script_ops, log)
    return report


def scripts_not_running(s, report):
    """Enabled script mods whose Lua was NOT put in the game by this apply (UE4SS missing, a foreign folder in the
    way...), so the summary never counts them as active."""
    running = set(report.get("scripts") or [])
    out = set()
    for mid, mdir, op in active_ops(s)[0]:
        if op["op"] == "lua" and scripts._source(mid, mdir, op)[0] not in running:
            out.add(mid)
    return sorted(out)


def apply(game, s, cfg=None, log=print, rotate=True, reuse_fresh=False):
    """Compose and deploy (or remove what we deployed when nothing is enabled). Returns the report.

    reuse_fresh: if what is deployed was marked fresh (mark_fresh) and was built from exactly the same inputs, do
    nothing, once. The game-launch path passes it, so a quick restart doesn't compose twice."""
    cfg = cfg or paths.load_config()
    try:                                                    # a skin whose mod is off goes back to a base-game one
        savegame.repair(game, s, log)
    except Exception as e:                                  # never let the save check block an apply
        log("note: equipped-character check skipped (%s)" % e)
    ops = active_ops(s)[0]
    script_ops = [o for o in ops if o[2]["op"] == "lua"]
    if not ops:
        # nothing to deploy: removing our pak can never double-apply, so it is never blocked by the checks below
        remove_deployed(game, s)
        _sync_scripts(game, s, [], log)                    # also takes out the UE4SS the manager installed
        log("nothing enabled: the manager's mod pak was removed from the game")
        if legacy_present(game):
            log("note: the old standalone music pak is still installed and keeps playing its music "
                "(use the orange \u201cRemove it\u201d button, or 'sgmm adopt-legacy')")
        return {"mods": [], "banks": [], "media": 0, "overlay": 0, "rotation": [], "overridden": []}
    if len(script_ops) == len(ops):                       # script mods only: no pak, so the pak checks don't apply
        check_mods(s)
        remove_deployed(game, s)
        done = _sync_scripts(game, s, script_ops, log)
        return {"mods": state.ranked(s, s["enabled"]), "banks": [], "media": 0, "overlay": 0, "rotation": [],
                "overridden": [], "scripts": done}
    _pak_checks(game, s)
    key = inputs_key(game, s)
    if reuse_fresh and _still_fresh(game, s, key):
        s["deployed"].pop("fresh_until", None)                  # once: the launch after a quick restart
        log("mods were applied moments ago and nothing changed since: nothing to do")
        return {"mods": state.ranked(s, s["enabled"]), "banks": [], "media": 0, "overlay": 0, "rotation": [],
                "overridden": [], "scripts": scripts.running_names(s), "reused": True}
    pak, report = compose(game, s, cfg, log, rotate)
    if pak is None:
        _remove_pak(game, s)                               # no bank/media/overlay ops; containers handled below
    else:
        dst = deployed_path(game)
        _deploy(pak, dst)
        s.setdefault("deployed", {}).update(pak=dst, sha256=_sha(dst), fingerprint=paks.fingerprint(game),
                                            size=os.path.getsize(dst), inputs=key)
        log("deployed %s (%.1f MB)" % (PAK_NAME, os.path.getsize(dst) / 1e6))
        # the work files are rebuilt on every apply; keeping them would double the space the mods take
        shutil.rmtree(os.path.join(paths.sub("build"), "stage"), ignore_errors=True)
        os.remove(pak)
    report["containers"] = deploy_containers(game, s, log)
    report["movies"] = deploy_movies(game, s, log)
    report["scripts"] = _sync_scripts(game, s, script_ops, log)
    return report
