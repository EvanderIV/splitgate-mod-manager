"""Read the game's own paks (read-only): AES key, Oodle decompressor, and extraction of pristine files.

Mods never ship game content. The manager extracts the few pristine files it needs (e.g. the soundbanks a mod
patches) from the player's own install into a cache keyed by the game's pak fingerprint, then composes mods
on top of those copies. Nothing in the game folder is modified by this module.
"""
import glob
import hashlib
import os
import shutil

from . import oodle, osdep, paths
from .vendor import find_aes, pakinfo

MOD_PAK_PREFIX = "pakchunk99"   # our own paks are never used as a source


class SetupError(RuntimeError):
    pass


def game_paks(game):
    d = paths.paks_dir(game)
    return sorted(os.path.join(d, f) for f in os.listdir(d)
                  if f.lower().endswith(".pak") and not f.lower().startswith(MOD_PAK_PREFIX))


def fingerprint(game):
    """Identifies the game build by its pak names+sizes (changes on a game update)."""
    h = hashlib.sha256()
    for p in game_paks(game):
        h.update(("%s:%d;" % (os.path.basename(p), os.path.getsize(p))).encode())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- Oodle
def oodle_candidates(cfg=None):
    """The decoders to try, in order: the built-in one (oodle-native/, open source; verified byte-identical to the
    Oodle DLL on all of Splitgate's audio), then only a library the player named in config 'oodle_dll'. The manager
    no longer looks for, bundles or needs Oodle's own (proprietary) DLL. Splitgate links Oodle statically."""
    cfg = cfg or paths.load_config()
    found = [oodle.BUILTIN] if oodle.builtin_available() else []
    explicit = cfg.get("oodle_dll")
    if explicit and os.path.isfile(explicit):
        found.append(explicit)
    return found


def locate_oodle(cfg=None):
    c = oodle_candidates(cfg)
    return c[0] if c else None


def describe_oodle(candidate):
    if candidate == oodle.BUILTIN:
        return "built-in decoder (no Wine or Oodle library needed)"
    return candidate


def _use_oodle(path, cfg=None):
    if callable(pakinfo._OODLE) and hasattr(pakinfo._OODLE, "close"):
        pakinfo._OODLE.close()
    pakinfo._OODLE = None
    pakinfo.BACKEND_FACTORY = lambda: oodle.backend(path, cfg)


def _done_with_oodle():
    if hasattr(pakinfo._OODLE, "close"):
        pakinfo._OODLE.close()          # stops the Wine helper on Linux
    pakinfo._OODLE = None


def _no_oodle_text():
    if not oodle.builtin_available():
        return ("This build of the manager is missing its Oodle decoder (bin/%s): get a complete copy of the "
                "manager." % osdep.program("sgmm-oodle"))
    return ("Please send Evan the log (data folder, logs/sgmm.log): the built-in decoder could not read this game "
            "version.")


def _extract_entry(f, entry, methods, candidates, state):
    """pakinfo.extract_entry with Oodle fallback: if the current DLL cannot decode the data, try the next."""
    while True:
        try:
            return pakinfo.extract_entry(f, entry, methods)
        except (RuntimeError, OSError) as e:
            if "oodle" not in str(e).lower() and not isinstance(e, OSError):
                raise
            state["i"] += 1
            if state["i"] >= len(candidates):
                raise SetupError("could not decompress the game's files: tried %s (last error: %s). %s"
                                 % (", ".join(describe_oodle(c) for c in candidates) or "none found",
                                    e, _no_oodle_text()))
            _use_oodle(candidates[state["i"]], state.get("cfg"))


# ---------------------------------------------------------------- AES key
def _key_cache():
    return os.path.join(paths.sub("cache"), "aes_key.txt")


def get_key(game):
    """The pak AES-256 key (bytes), found by scanning the game's own exe; cached and re-validated."""
    paks = game_paks(game)
    probe = next((p for p in paks if p.endswith("pakchunk3-WindowsNoEditor.pak")), paks[0])
    with open(probe, "rb") as f:
        ft = pakinfo.read_footer(f)
        f.seek(ft["index_offset"])
        block = f.read(16)
    try:
        k = bytes.fromhex(open(_key_cache()).read().strip())
        if find_aes.valid(k, block):
            return k
    except (OSError, ValueError):
        pass
    data = open(paths.exe_path(game), "rb").read()
    seen = set()
    for k in find_aes.candidates(data):
        if k in seen:
            continue
        seen.add(k)
        if find_aes.valid(k, block):
            open(_key_cache(), "w").write(k.hex())
            return k
    raise SetupError("could not find the pak AES key in the game exe (unsupported game build?)")


# ---------------------------------------------------------------- extraction
def _prepare(game, cfg=None):
    pakinfo.KEY = get_key(game)
    cands = oodle_candidates(cfg)
    if cands:
        _use_oodle(cands[0], cfg)
    return cands


def base_dir(game):
    return paths.sub("cache", "base", fingerprint(game))


def ensure_base(game, wanted, cfg=None, log=print):
    """Make sure every wanted file (game-relative, e.g. 'PortalWars/Content/WwiseAudio/Windows/SB_Lobby.bnk')
    exists in the pristine cache; extract the missing ones from the game's paks. Returns {rel: abs_path}."""
    root = base_dir(game)
    out = {w: os.path.join(root, *w.split("/")) for w in wanted}
    missing = [w for w in wanted if not os.path.isfile(out[w])]
    if not missing:
        return out
    for old in glob.glob(os.path.join(os.path.dirname(root), "*")):
        if os.path.normcase(old) != os.path.normcase(root):
            shutil.rmtree(old, ignore_errors=True)          # banks cached from an earlier game version
    cands = _prepare(game, cfg)
    ostate = {"i": 0, "cfg": cfg}
    try:
        _extract_missing(game, missing, out, cands, ostate, log)
    finally:
        _done_with_oodle()
    return out


def _extract_missing(game, missing, out, cands, ostate, log):
    need = {w.lower(): w for w in missing}
    log("extracting %d pristine file(s) from the game's paks..." % len(missing))
    for pak in game_paks(game):
        if not need:
            break
        try:
            with open(pak, "rb") as f:
                ft = pakinfo.read_footer(f)
                mount, _n, files = pakinfo.read_index(f, ft)
                for full, entry in files:
                    rel = full.replace("../../../", "", 1)
                    while "//" in rel:                 # some entries are stored as "WwiseAudio//Wwise_IDs.h"
                        rel = rel.replace("//", "/")
                    key = rel.lower()
                    if entry is None or key not in need:
                        continue
                    if entry["method"] != 0 and ft["compression_methods"][entry["method"] - 1].lower() == "oodle" \
                            and not cands:
                        raise SetupError("%s is Oodle-compressed but there is no decoder. %s"
                                         % (rel, _no_oodle_text()))
                    data = _extract_entry(f, entry, ft["compression_methods"], cands, ostate)
                    dst = out[need.pop(key)]
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with open(dst + ".part", "wb") as o:
                        o.write(data)
                    os.replace(dst + ".part", dst)
                    log("  extracted %s (%d bytes) from %s" % (rel, len(data), os.path.basename(pak)))
        except SetupError:
            raise
        except Exception as e:  # IoStore stub paks and other formats we do not read
            if os.environ.get("SGMM_DEBUG"):
                import traceback
                traceback.print_exc()
            continue
    if need:
        raise SetupError("not found in any game pak: %s" % ", ".join(need.values()))
