"""Persistent manager state: installed mods, which are enabled, their option values, deployment record."""
import json
import os
import time

from . import paths

DEFAULT = {"installed": {}, "enabled": [], "options": {}, "deployed": {}, "rotation": {}, "priority": {},
           "scripts": []}


def _file():
    return os.path.join(paths.home(), "state.json")


def load():
    s = json.loads(json.dumps(DEFAULT))
    try:
        with open(_file(), encoding="utf-8") as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save(s):
    tmp = _file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
    for attempt in range(100):
        try:
            return os.replace(tmp, _file())
        except PermissionError:          # Windows refuses while the window is reading the file: it is brief
            if attempt == 99:
                raise
            time.sleep(0.01)


def mods_dir():
    return paths.sub("mods")


def mod_dir(mod_id, version):
    return os.path.join(mods_dir(), mod_id, version)


def manifest(s, mod_id):
    info = s["installed"][mod_id]
    try:
        with open(os.path.join(info["dir"], "mod.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise RuntimeError("the files for mod %r are missing (was the folder moved or renamed?): %s\n"
                           "Remove the mod, then install it again." % (mod_id, info["dir"]))


def option_values(s, mod_id):
    """Option values for a mod: manifest defaults overridden by the user's choices."""
    m = manifest(s, mod_id)
    vals = {k: spec.get("default") for k, spec in m.get("options", {}).items()}
    vals.update(s["options"].get(mod_id, {}))
    return vals


# ---------------------------------------------------------------- priorities (higher number wins)
def priority(s, mod_id):
    return s.get("priority", {}).get(mod_id, 0)


def next_priority(s):
    """New mods go on top: a mod you add later is usually meant to override the earlier ones."""
    return max([0] + list(s.get("priority", {}).values())) + 1


def ranked(s, ids=None):
    """Mod ids from LOWEST to HIGHEST priority (ties broken by id so the order is deterministic)."""
    ids = list(s["installed"] if ids is None else ids)
    return sorted(ids, key=lambda m: (priority(s, m), m))


def move(s, mod_id, direction):
    """Swap a mod with its neighbour in the priority order ('up' = higher priority) and renumber 1..n."""
    order = ranked(s)
    i = order.index(mod_id)
    j = i + (1 if direction == "up" else -1)
    if 0 <= j < len(order):
        order[i], order[j] = order[j], order[i]
    s["priority"] = {m: n + 1 for n, m in enumerate(order)}
