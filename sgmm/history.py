"""A small local record of which mod versions were on this computer, and when: history.jsonl in the data folder,
one JSON object per line. It stays on the computer. Writing it must never get in the way of installing anything.
"""
import json
import os
import time

from . import paths

MAX_BYTES = 256 * 1024          # beyond this the oldest entries are dropped
KEEP = 1000                     # entries kept when trimming (well over a year of heavy use)
WORDS = {"installed": "Installed", "updated": "Updated", "downgraded": "Downgraded", "reinstalled": "Reinstalled",
         "removed": "Removed", "noted": "Already installed"}


def file():
    return os.path.join(paths.home(), "history.jsonl")


def entries(mid=None):
    """Recorded events, oldest first; for one mod if `mid` is given. Unreadable lines are skipped."""
    found = []
    try:
        with open(file(), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    if "id" in e and "action" in e and (mid is None or e["id"] == mid):
                        found.append(e)
                except (ValueError, TypeError):
                    pass
    except OSError:
        pass
    return found


def _write(entry):
    try:
        line = json.dumps(entry) + "\n"
        with open(file(), "a", encoding="utf-8") as f:
            f.write(line)
        if os.path.getsize(file()) > MAX_BYTES:
            kept = entries()[-KEEP:]
            tmp = file() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(e) + "\n" for e in kept)
            os.replace(tmp, file())
    except OSError:
        pass


def _add(mid, name, action, old=None, new=None, source=None):
    e = {"time": time.strftime("%Y-%m-%d %H:%M"), "id": mid, "name": name, "action": action}
    for key, value in (("from", old), ("to", new), ("source", source)):
        if value:
            e[key] = value
    _write(e)


def installed(mid, name, old, new, source):
    """A mod's files arrived: `old` is the version it replaced (None for a new mod). source: catalog|file|folder."""
    from . import catalog
    action = ("installed" if not old else "updated" if catalog.newer(new, old)
              else "downgraded" if catalog.newer(old, new) else "reinstalled")
    _add(mid, name, action, old, new, source)


def removed(mid, name, version):
    _add(mid, name, "removed", old=version)


def sync(s):
    """Bring the record up to date with changes made behind the manager's back: mods installed before there was a
    record, and linked folders whose files now carry another version. Returns True if `s` was changed."""
    from . import state
    changed = False
    known = {e["id"] for e in entries()}
    for mid, info in s["installed"].items():
        if info.get("linked"):
            try:
                version = state.manifest(s, mid)["version"]
            except Exception:                       # folder gone or broken: nothing to learn from it
                version = info["version"]
            if version != info["version"]:
                installed(mid, info.get("name", mid), info["version"], version, "folder")
                info["version"], changed = version, True
                known.add(mid)
        if mid not in known:
            _add(mid, info.get("name", mid), "noted", new=info["version"])
    return changed


def previous_version(mid, current):
    """(version, when it was replaced) of the last version that was here before `current`, or None."""
    for e in reversed(entries(mid)):
        old = e.get("from")
        if old and old != current:
            return old, e.get("time", "")
    return None


def describe(e):
    """'Updated v1.0.0 -> v1.1.0' for one entry."""
    old, new = e.get("from"), e.get("to")
    if old and new and old != new:
        versions = "v%s → v%s" % (old, new)
    else:
        versions = "v%s" % (new or old or "?")
    return "%s %s" % (WORDS.get(e["action"], e["action"].title()), versions)


def timeline():
    """Every event, newest first, each with a headline and a sentence saying what you had until then."""
    since, out = {}, []                     # mod id -> (version, when it arrived; None if before the record)
    for e in entries():
        mid, when = e["id"], e.get("time", "?")
        old, new, action = e.get("from"), e.get("to"), e["action"]
        had = since.get(mid)
        started = had[1] if had and had[0] == old else None
        if action == "noted":
            detail = "You already had v%s when the history began (%s)." % (new, when)
        elif old and action != "reinstalled":
            span = "from %s until %s" % (started, when) if started else "until %s" % when
            detail = "You had v%s %s." % (old, span)
        elif action == "reinstalled":
            detail = "v%s was installed again on %s." % (new, when)
        else:
            detail = "First recorded install, %s." % when
        out.append({"id": mid, "name": e.get("name", mid), "time": when, "action": action,
                    "headline": describe(e), "detail": detail})
        if action == "removed":
            since.pop(mid, None)
        elif new:
            if not (action == "reinstalled" and had and had[0] == new):
                since[mid] = (new, None if action == "noted" else when)
    return out[::-1]


def lines(mid, limit=3):
    """The newest events of a mod as readable lines, newest first."""
    return ["%s   %s" % (e.get("time", ""), describe(e)) for e in reversed(entries(mid)[-limit:])]


def notes(e, log):
    """The change notes behind one event: [(version, message)], newest first. For a change of version, those of every
    version between the two (going down, they are what was undone). log: {version: [messages]}."""
    from .catalog import _version_key as key
    old, new = e.get("from"), e.get("to")
    if e["action"] == "removed" or not new:
        return []
    if old and old != new:
        low, high = sorted((key(old), key(new)))
        versions = [v for v in log if low < key(v) <= high]
    else:
        base = new[:-4] if new.endswith("+dev") else new       # a test build: the commit it was built on
        versions = [v for v in log if v == base]
    return [(v, m) for v in sorted(versions, key=key, reverse=True) for m in log[v]]
