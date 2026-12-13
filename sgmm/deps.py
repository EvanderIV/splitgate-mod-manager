"""Mod dependencies: who needs what, and what has to be installed or switched on to satisfy it (no UI here).

mod.json and catalog entries may carry
    "dependencies": ["some-library", {"id": "other-library", "version": "1.2.0"}]     # "version" = at least this
"""
import os

from . import catalog, state


def requirements(manifest):
    """[(mod id, minimum version or None)] that a manifest or catalog entry declares."""
    manifest = manifest or {}
    found = {}
    for item in list(manifest.get("dependencies", [])) + list(manifest.get("requires_mods", [])):
        if isinstance(item, str):
            found.setdefault(item, None)
        elif isinstance(item, dict) and isinstance(item.get("id"), str):
            found[item["id"]] = item.get("version") or found.get(item["id"])
    return list(found.items())


def manifest_of(s, mid):
    """An installed mod's manifest, or None if it is not installed or its files are gone."""
    if mid not in s["installed"]:
        return None
    try:
        return state.manifest(s, mid)
    except Exception:
        return None


def too_old(version, minimum):
    return bool(minimum) and catalog.newer(minimum, version)


class Plan:
    def __init__(self):
        self.install = []      # ids to download from the catalog, each after the mods it depends on
        self.enable = []       # ids already installed that only need switching on
        self.missing = []      # (id, why it cannot be satisfied)


def plan(s, remote, roots):
    """What the mods in `roots` need. roots: {mod id: its manifest or catalog entry, as it WILL be installed}.
    The roots themselves are never listed."""
    out, wanted, seen = Plan(), {}, set()

    def visit(mid, manifest):
        for dep, minimum in requirements(manifest):
            if dep in roots:
                continue
            if minimum and (dep not in wanted or catalog.newer(minimum, wanted[dep])):
                wanted[dep] = minimum
                seen.discard(dep)                      # a stricter requirement: look at it again
            if dep in seen:                            # shared libraries, and loops, are handled once
                continue
            seen.add(dep)
            minimum = wanted.get(dep)
            info, installed = s["installed"].get(dep), manifest_of(s, dep)
            if installed is not None and not too_old(info["version"], minimum):
                visit(dep, installed)
                if dep not in s["enabled"] and dep not in out.enable:
                    out.enable.append(dep)
                continue
            entry = remote.get(dep)
            problem = None
            if info and info.get("linked"):
                problem = "the linked folder is older than version %s" % minimum
            elif entry is None:
                problem = "not found in any catalog"
            elif too_old(entry.get("version", "0"), minimum):
                problem = "needs version %s, the catalog only has %s" % (minimum, entry.get("version"))
            if problem:
                out.missing = [m for m in out.missing if m[0] != dep] + [(dep, problem)]
                continue
            visit(dep, entry)
            if dep not in out.install:
                out.install.append(dep)
    for mid, manifest in roots.items():
        visit(mid, manifest)
    return out


def unmet(s, mid):
    """The direct requirements of an installed mod that are not satisfied right now: [(id, why)]."""
    problems = []
    for dep, minimum in requirements(manifest_of(s, mid)):
        info = s["installed"].get(dep)
        if info is None:
            problems.append((dep, "not installed"))
        elif too_old(info["version"], minimum):
            problems.append((dep, "needs version %s or newer" % minimum))
        elif dep not in s["enabled"]:
            problems.append((dep, "switched off"))
    return problems


def dependents(s, mid, enabled_only=True):
    """Mods that need `mid`, directly or through another mod, in priority order: the enabled ones, or (for
    removal) every installed one."""
    found = {mid}
    grew = True
    while grew:
        grew = False
        for other in (s["enabled"] if enabled_only else s["installed"]):
            if other not in found and any(d in found for d, _v in requirements(manifest_of(s, other))):
                found.add(other)
                grew = True
    return [m for m in reversed(state.ranked(s)) if m in found and m != mid]


def installed_size(s, mid, entry=None):
    """Bytes an installed mod's files take, from its manifest, else by looking, else the catalog's figure."""
    manifest = manifest_of(s, mid) or {}
    total = sum(f.get("size", 0) for f in manifest.get("files", []))
    if not total and mid in s["installed"]:
        for folder, _dirs, files in os.walk(s["installed"][mid]["dir"]):
            total += sum(os.path.getsize(os.path.join(folder, f)) for f in files)
    return total or install_size(entry)


def install_size(entry):
    """Bytes a catalog entry takes once installed (the download's size if the catalog does not say)."""
    entry = entry or {}
    return int(entry.get("installed_size") or entry.get("package", {}).get("size") or 0)
