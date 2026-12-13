"""The Steam launch option: read what the player has, and build the line to paste that keeps all of it.

The manager never writes Steam's files (Steam rewrites them on exit, and editing them while it runs is unsafe). It
reads the current option from <Steam>/userdata/<account>/config/localconfig.vdf and hands the player a new line:

  gamemoderun %command%   ->   WINEDLLOVERRIDES="dwmapi=n,b" gamemoderun "<launcher>" %command%     (Linux)

Rules (docs/LINUX.md, section 7): the player's wrappers and variables stay, an older copy of ours is dropped (so
pasting twice is harmless), our launcher goes last before %command% (so their wrappers wrap it too), and on Linux
UE4SS's proxy dwmapi.dll is allowed to load (Wine prefers its built-in one otherwise).
"""
import os
import re

from . import osdep, paths

STEAMID64_BASE = 76561197960265728
DLL_OVERRIDE = "dwmapi=n,b"
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


# ---------------------------------------------------------------- VDF (Valve's text KeyValues)
class VdfError(ValueError):
    pass


def parse_vdf(text):
    """Nested dicts of a text VDF. Keys keep their case; use get_ci to look them up."""
    pos, n = 0, len(text)

    def token():
        nonlocal pos
        while pos < n:
            c = text[pos]
            if c.isspace():
                pos += 1
            elif text.startswith("//", pos):
                end = text.find("\n", pos)
                pos = n if end < 0 else end + 1
            else:
                break
        if pos >= n:
            return None
        c = text[pos]
        if c in "{}":
            pos += 1
            return c
        if c == '"':
            pos += 1
            out = []
            while pos < n and text[pos] != '"':
                if text[pos] == "\\" and pos + 1 < n:
                    out.append({"n": "\n", "t": "\t"}.get(text[pos + 1], text[pos + 1]))
                    pos += 2
                else:
                    out.append(text[pos])
                    pos += 1
            if pos >= n:
                raise VdfError("unterminated string")
            pos += 1
            return ("s", "".join(out))
        start = pos
        while pos < n and not text[pos].isspace() and text[pos] not in '{}"':
            pos += 1
        return ("s", text[start:pos])

    def block(top):
        d = {}
        while True:
            k = token()
            if k is None:
                if top:
                    return d
                raise VdfError("missing }")
            if k == "}":
                if top:
                    raise VdfError("unexpected }")
                return d
            if k == "{":
                raise VdfError("unexpected {")
            v = token()
            if v is None:
                raise VdfError("key without value")
            if v == "{":
                d[k[1]] = block(False)
            elif v == "}":
                raise VdfError("unexpected }")
            else:
                d[k[1]] = v[1]

    return block(True)


def get_ci(d, *keys):
    """d[k1][k2]... with case-insensitive keys, or None."""
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = next((v for kk, v in d.items() if kk.lower() == k.lower()), None)
    return d


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_vdf(f.read())


def account_folder(root):
    """(userdata/<id> folder, why-not). The most recent login if Steam says so; the only account otherwise."""
    users = os.path.join(root, "userdata")
    try:
        present = sorted(d for d in os.listdir(users) if d.isdigit() and d != "0")
    except OSError:
        return None, "no userdata folder in %s" % root
    try:
        logins = get_ci(_read(os.path.join(root, "config", "loginusers.vdf")), "users") or {}
        recent = [sid for sid, u in logins.items() if str(get_ci(u, "MostRecent")) == "1" and sid.isdigit()]
        if len(recent) == 1:
            acc = str(int(recent[0]) - STEAMID64_BASE)
            if acc in present:
                return os.path.join(users, acc), None
    except (OSError, VdfError):
        pass
    if len(present) == 1:
        return os.path.join(users, present[0]), None
    return None, ("several Steam accounts and none marked as the last login" if present else "no Steam account found")


def current(game=None):
    """(the player's current launch option text, why-unknown). why is None when it was read (text may be "")."""
    game = game or paths.find_game()
    root, _kind = paths.steam_of(game)
    if not root:
        return "", "the game is not in a Steam library the manager knows"
    acc, why = account_folder(root)
    if not acc:
        return "", why
    try:
        cfg = _read(os.path.join(acc, "config", "localconfig.vdf"))
    except OSError:
        return "", None                                   # never set anything: nothing to keep
    except VdfError as e:
        return "", "Steam's localconfig.vdf could not be read (%s)" % e
    apps = get_ci(cfg, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
    return str(get_ci(apps, paths.APP_ID, "LaunchOptions") or ""), None


# ---------------------------------------------------------------- composing the line
def tokens(text, posix):
    """[(raw, value)]: shell-like words, keeping each word's original quoting. posix: backslash escapes (Linux)."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        start, val, quote = i, [], None
        while i < n and (quote or not text[i].isspace()):
            c = text[i]
            if quote:
                if c == quote:
                    quote = None
                elif c == "\\" and posix and quote == '"' and i + 1 < n and text[i + 1] in '"\\$`':
                    i += 1
                    val.append(text[i])
                else:
                    val.append(c)
            elif c in "\"'":
                quote = c
            elif c == "\\" and posix and i + 1 < n:
                i += 1
                val.append(text[i])
            else:
                val.append(c)
            i += 1
        out.append((text[start:i], "".join(val)))
    return out


def _base(value):
    name = re.split(r"[\\/]", value)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _is_repo_launcher(path):
    """splitgate-mods/launch.py runs this manager from source, so it is one of ours; music-manager/scripts/launch.py
    is the old standalone music launcher, which would bring the legacy pak back."""
    if path.replace("\\", "/").lower().endswith("music-manager/scripts/launch.py"):
        return True
    return os.path.isdir(os.path.join(os.path.dirname(path), "mod-manager", "sgmm"))


def _drop_ours(prefix):
    """Remove any earlier copy of our launcher or of the manager's own launch wrapper from the prefix."""
    out, i = [], 0
    while i < len(prefix):
        raw, val = prefix[i]
        base = _base(val)
        if base == "sgmm-launcher":
            i += 1
            continue
        rest = [v for _r, v in prefix[i + 1:i + 4]]
        if base in ("splitgatemodmanager", "sgmm") and rest[:1] == ["launch"]:
            i += 2 + (rest[1:2] == ["--"])
            continue
        if rest[:3] == ["-m", "sgmm", "launch"]:                 # python -m sgmm launch --
            i += 4 + ([v for _r, v in prefix[i + 4:i + 5]] == ["--"])
            continue
        if base == "sgmm_entry.py" and rest[:1] == ["launch"]:     # python /path/sgmm_entry.py launch --
            if out and _base(out[-1][1]).startswith("python"):
                out.pop()
            i += 2 + (rest[1:2] == ["--"])
            continue
        if base == "launch.py" and _is_repo_launcher(val):          # the repository's universal launch.py
            if out and _base(out[-1][1]).startswith("python"):
                out.pop()
            i += 1
            continue
        out.append((raw, val))
        i += 1
    return out


def _quote(path):
    return '"%s"' % path


GAMEMODE = "gamemoderun"


def has_gamemode(existing, linux=True):
    words = tokens(existing or "", posix=linux)
    at = next((k for k, (raw, _v) in enumerate(words) if raw == "%command%"), len(words))
    return any(_base(v) == GAMEMODE for _r, v in words[:at])


def _set_gamemode(prefix, on):
    """on=True: make sure gamemoderun wraps the game (right after the variables, so it wraps every other wrapper
    too); on=False: take it out. Where the player already has it, it stays where they put it."""
    present = [k for k, (_r, v) in enumerate(prefix) if _base(v) == GAMEMODE]
    if on and not present:
        at = next((k for k, (_r, v) in enumerate(prefix) if not _ASSIGN.match(v)), len(prefix))
        prefix.insert(at, (GAMEMODE, GAMEMODE))
    elif not on:
        prefix[:] = [w for k, w in enumerate(prefix) if k not in present]


def compose(existing, launcher, linux, switches=(), gamemode=None):
    """The new launch option. launcher: the command that applies mods (a path, or a pre-quoted command), or None
    when there is none (Flatpak basic mode): then the game switches are written into the line instead.
    gamemode: None keeps whatever the player has; True/False adds or removes gamemoderun (Linux only)."""
    words = tokens(existing or "", posix=linux)
    at = next((k for k, (raw, _v) in enumerate(words) if raw == "%command%"), None)
    prefix, suffix = ([], words) if at is None else (words[:at], words[at + 1:])
    prefix = _drop_ours(prefix)
    if linux and gamemode is not None:
        _set_gamemode(prefix, gamemode)
    if linux:
        for k, (raw, val) in enumerate(prefix):
            if val.startswith("WINEDLLOVERRIDES="):
                overrides = val.split("=", 1)[1]
                if "dwmapi" not in overrides.lower():
                    joined = ";".join(filter(None, [overrides, DLL_OVERRIDE]))
                    prefix[k] = ('WINEDLLOVERRIDES="%s"' % joined, "WINEDLLOVERRIDES=" + joined)
                break
        else:
            prefix.insert(0, ('WINEDLLOVERRIDES="%s"' % DLL_OVERRIDE, "WINEDLLOVERRIDES=" + DLL_OVERRIDE))
    if launcher:
        prefix.append((launcher if launcher.startswith('"') else _quote(launcher), launcher))
    else:
        # switches only a mod can ask for were put there by us: drop the ones no enabled mod wants any more
        from .launch_args import APPROVED
        ours = {a.lower() for a in APPROVED} - {s.lower() for s in switches}
        suffix = [(r, v) for r, v in suffix if v.lower() not in ours]
        have = {v.lower() for _r, v in suffix}
        suffix += [(s, s) for s in switches if s.lower() not in have]
    return " ".join([r for r, _v in prefix] + ["%command%"] + [r for r, _v in suffix])


def normalized(line, linux=True):
    """The words as the shell sees them, so quoting or spacing differences don't count as a change."""
    return [v for _r, v in tokens(line or "", posix=linux)]


def kept(existing, linux):
    """The player's own words that the new line keeps (for 'Kept your options: ...')."""
    words = tokens(existing or "", posix=linux)
    at = next((k for k, (raw, _v) in enumerate(words) if raw == "%command%"), None)
    prefix, suffix = ([], words) if at is None else (words[:at], words[at + 1:])
    return [r for r, _v in _drop_ours(prefix) + suffix]
