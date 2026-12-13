"""Which mods the window lists, and in what order (no UI here).

Catalog entries may carry "downloads" (a number, for Popular) and "updated" (ISO date, for Newest). Mods without
them count as zero downloads / oldest, and ties are listed A-Z.
"""
import os
import time

from . import fuzzy

# the sort choices of each tab; the first is its default
SORTS = {"installed": (("priority", "Priority"), ("alphabetical", "Alphabetical"), ("newest", "Newest")),
         "store": (("popular", "Popular"), ("alphabetical", "Alphabetical"), ("newest", "Newest"))}
# categories a mod may declare in mod.json / its catalog entry: "side": one of SIDES, "tags": any of TAGS
SIDES = (("client", "Client-side"), ("server", "Server-side"), ("both", "Client-Server"))
SIDE_NOTES = {"both": "every player needs it"}
TAGS = (("skins", "Skins"), ("sounds", "Sounds"), ("ui", "UI/UX"), ("gameplay", "Gameplay"))
# what the arrow means for each sort: (default direction, reversed)
DIRECTIONS = {"priority": ("Highest priority first", "Lowest priority first"),
              "popular": ("Most popular first", "Least popular first"),
              "alphabetical": ("A to Z", "Z to A"),
              "newest": ("Newest first", "Oldest first")}


def name_of(s, remote, mid):
    return s["installed"].get(mid, {}).get("name") or remote.get(mid, {}).get("name") or mid


def description_of(s, remote, mid):
    info = s["installed"].get(mid)
    if info:
        try:
            from . import state
            text = state.manifest(s, mid).get("description")
            if text:
                return text
        except Exception:                      # missing or broken mod folder: fall back to the catalog's text
            pass
    return remote.get(mid, {}).get("description", "")


def downloads_of(remote, mid):
    try:
        return int(remote.get(mid, {}).get("downloads", 0))
    except (TypeError, ValueError):
        return 0


def date_of(s, remote, mid):
    if mid in remote:
        return str(remote[mid].get("updated", ""))
    try:                                       # installed from a file: when it arrived on this computer
        when = os.path.getmtime(os.path.join(s["installed"][mid]["dir"], "mod.json"))
    except (KeyError, OSError):
        return ""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))


def categories_of(s, remote, mid):
    """(side or None, [tags]) as declared by the installed mod, else by the catalog. Unknown values are ignored."""
    sources = []
    if mid in s["installed"]:
        try:
            from . import state
            sources.append(state.manifest(s, mid))
        except Exception:
            pass
    sources.append(remote.get(mid, {}))
    side = next((x["side"] for x in sources if x.get("side") in dict(SIDES)), None)
    tags = []
    for x in sources:
        if isinstance(x.get("tags"), list):
            tags = [t for t, _label in TAGS if t in x["tags"]]
        if tags:
            break
    return side, tags


def listing(s, remote, view="all", query="", sort="popular", reverse=False, sides=None, tags=None):
    """Mod ids to show. view: all | store (everything the catalogs offer) | installed.
    sides / tags: the categories still allowed (None = all). A mod is hidden when its side is not allowed, or
    when it has tags and none of them is allowed. Mods that declare nothing are never hidden by these."""
    if view == "store":
        ids = list(remote)
    elif view == "installed":
        ids = list(s["installed"])
    else:
        ids = list(set(s["installed"]) | set(remote))
    if sides is not None or tags is not None:
        def allowed(mid):
            side, own = categories_of(s, remote, mid)
            return ((sides is None or side is None or side in sides)
                    and (tags is None or not own or any(t in tags for t in own)))
        ids = [m for m in ids if allowed(m)]
    if query.strip():
        ids = [m for m in ids
               if fuzzy.matches(query, (name_of(s, remote, m), m), (description_of(s, remote, m),))]
    ids.sort(key=lambda m: (name_of(s, remote, m).lower(), m))                      # A-Z, also the tie-breaker
    if sort == "alphabetical":
        return ids[::-1] if reverse else ids
    if sort == "priority":                                                          # installed mods only
        from . import state
        order = state.ranked(s)                                                     # lowest first
        ids.sort(key=lambda m: order.index(m) if m in order else -1, reverse=not reverse)
        return ids
    key = (lambda m: downloads_of(remote, m)) if sort == "popular" else (lambda m: date_of(s, remote, m))
    return sorted(ids, key=key, reverse=not reverse)                               # stable: ties stay A-Z
