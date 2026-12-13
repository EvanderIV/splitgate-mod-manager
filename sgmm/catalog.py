"""Mod catalog + package handling.

catalog.json (hosted, e.g. https://eminich.com/splitgate-mods/catalog.json; file:// and local paths also work):
  {"schema": 1, "mods": [{"id", "name", "version", "description",
                          "package": {"url": "mods/music/1.0.0/music-1.0.0.zip", "sha256": "...", "size": 123}}]}
  Relative URLs resolve against the catalog's own URL.

A package is a zip containing mod.json (see docs/MOD_FORMAT.md) and the files it lists. Every downloaded
package is verified against the catalog's SHA-256, and every file inside against mod.json's `files` list,
before it is installed. Packages never contain game content.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import urllib.parse
import urllib.request
import zipfile

from . import history, paths, state

TIMEOUT = 30
KEEP_VERSIONS = 2                   # earlier versions of a mod kept on disk, for rolling back without a download
FOLDER = "folder"                   # the choice that goes back to a linked working folder


def _open(url, auth=None):
    if os.path.exists(url):  # plain local path
        return open(url, "rb")
    req = urllib.request.Request(url, headers={"User-Agent": "SplitgateModManager"})
    if auth:
        if auth.get("type") == "basic":
            tok = base64.b64encode(("%s:%s" % (auth["user"], auth["password"])).encode()).decode()
            req.add_header("Authorization", "Basic " + tok)
        elif auth.get("type") == "bearer":
            req.add_header("Authorization", "Bearer " + auth["token"])
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def resolve(base, ref):
    if os.path.exists(base) and not urllib.parse.urlparse(base).scheme.startswith("file"):
        return os.path.normpath(os.path.join(os.path.dirname(base), ref))
    return urllib.parse.urljoin(base, ref)


def _fetch_one(url, auth):
    with _open(url, auth) as r:
        cat = json.loads(r.read().decode("utf-8"))
    for m in cat.get("mods", []):
        m["package"]["url"] = resolve(url, m["package"]["url"])
        older = []
        for v in m.get("versions") or []:                       # earlier versions, for rolling back
            if isinstance(v, dict) and safe_version(v.get("version")) and (v.get("package") or {}).get("url"):
                v["package"]["url"] = resolve(url, v["package"]["url"])
                older.append(v)
        m["versions"] = older
        if m.get("icon"):
            m["icon"] = resolve(url, m["icon"])
        m["_auth"] = auth                      # remembered so the download uses the same credentials
        m["_catalog"] = url
    return cat


def fetch_catalog(cfg=None, errors=None):
    """Merged catalog: the main catalog_url plus every entry of extra_catalogs. The first catalog that lists a mod id
    wins. An unreachable extra catalog is skipped (its error is appended to `errors` if given); the main one must work."""
    cfg = cfg or paths.load_config()
    cat = _fetch_one(cfg["catalog_url"], cfg.get("auth"))
    seen = {m["id"] for m in cat["mods"]}
    for extra in cfg.get("extra_catalogs", []):
        url, auth = (extra, cfg.get("auth")) if isinstance(extra, str) else (extra["url"], extra.get("auth", cfg.get("auth")))
        try:
            for m in _fetch_one(url, auth)["mods"]:
                if m["id"] not in seen:
                    cat["mods"].append(m)
                    seen.add(m["id"])
        except Exception as e:
            if errors is not None:
                errors.append("%s: %s" % (url, e))
    from . import scripts
    scripts.remember_catalog(cat)             # the Lua folder names, for the hot-load stubs at the next apply
    return cat


def fetch_icon(entry, cfg=None):
    """Download (and cache) a catalog entry's square icon. Returns a local path or None. Never raises."""
    url = entry.get("icon")
    if not url:
        return None
    auth = entry.get("_auth", (cfg or paths.load_config()).get("auth"))
    ext = os.path.splitext(urllib.parse.urlparse(url).path)[1] or ".png"
    dest = os.path.join(paths.sub("cache", "icons"), "%s-%s%s" % (entry["id"], entry.get("version", "0"), ext))
    if os.path.isfile(dest):
        return dest
    try:
        with _open(url, auth) as r, open(dest + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(dest + ".part", dest)
        return dest
    except Exception:
        return None


def installed_icon(info):
    p = os.path.join(info["dir"], "icon.png")
    return p if os.path.isfile(p) else None


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def download(url, dest, sha256=None, cfg=None):
    cfg = cfg or paths.load_config()
    tmp = dest + ".part"
    with _open(url, cfg.get("auth")) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if sha256 and sha256_file(tmp).lower() != sha256.lower():
        os.remove(tmp)
        raise ValueError("checksum mismatch for %s (corrupt download or tampered package)" % url)
    os.replace(tmp, dest)
    return dest


def _version_key(v):
    parts = [(1, int(x), "") if x.isdigit() else (0, 0, x) for x in re.split(r"[.+_-]", str(v))]
    while parts and parts[-1] == (1, 0, ""):            # 1.0 == 1.0.0
        parts.pop()
    return parts


def newer(a, b):
    """Is version a newer than version b? Numeric parts compare as numbers (1.10 > 1.9)."""
    return _version_key(a) > _version_key(b)


def updates(s, remote):
    """Ids of installed mods the catalog (a {id: entry} dict) has a newer version of, in priority order.
    Linked folders are the author's working copy and are never offered an update; neither is a version the player
    rolled back to ("held")."""
    return [m for m in reversed(state.ranked(s))
            if m in remote and not s["installed"][m].get("linked") and not s["installed"][m].get("held")
            and newer(remote[m]["version"], s["installed"][m]["version"])]


def safe_version(v):
    """Whether v can be used as a version: it becomes a folder name that we delete and replace."""
    return isinstance(v, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", v))


def _safe_id(mid):
    return isinstance(mid, str) and mid.replace("-", "").replace("_", "").isalnum()


def _register(s, mid, info):
    """Make `info` the installed copy of a mod. The copy it replaces stays on disk (the newest KEEP_VERSIONS of
    them), and a linked working folder is remembered, so the player can go back."""
    old = s["installed"].get(mid) or {}
    kept = list(old.get("kept", []))
    if old and not old.get("linked"):
        kept.insert(0, old["version"])
    link = old["dir"] if old.get("linked") else old.get("link")
    if link and not info.get("linked"):
        info["link"] = link                                     # never deleted: it is the author's source
    here = []
    for v in kept:
        in_use = v == info["version"] and not info.get("linked")
        if not in_use and v not in here and os.path.isdir(state.mod_dir(mid, v)):
            here.append(v)
    for v in here[KEEP_VERSIONS:]:
        shutil.rmtree(state.mod_dir(mid, v), ignore_errors=True)
    if here:
        info["kept"] = here[:KEEP_VERSIONS]
    s["installed"][mid] = info


def unpack(zip_path, dest_for):
    """Extract + verify a package zip. dest_for(id, version) gives the folder; returns the manifest."""
    with zipfile.ZipFile(zip_path) as z:
        man = json.loads(z.read("mod.json").decode("utf-8"))
        if man.get("schema") != 1:
            raise ValueError("unsupported mod.json schema %r" % man.get("schema"))
        mid, ver = man["id"], man["version"]
        if not _safe_id(mid):
            raise ValueError("bad mod id %r" % mid)
        if not safe_version(ver):
            raise ValueError("bad mod version %r" % ver)
        dest = dest_for(mid, ver)
        new = dest + ".new"                                       # unpack and verify here; keep any old copy until then
        shutil.rmtree(new, ignore_errors=True)
        os.makedirs(new)
        try:
            root = os.path.realpath(new)
            for name in z.namelist():
                target = os.path.realpath(os.path.join(new, name))
                if not target.startswith(root + os.sep) and target != root:
                    raise ValueError("unsafe path in package: %s" % name)
            z.extractall(new)
            for f in man.get("files", []):
                p = os.path.join(new, *f["path"].split("/"))
                if not os.path.isfile(p) or sha256_file(p).lower() != f["sha256"].lower():
                    raise ValueError("file %s in package %s failed verification" % (f["path"], mid))
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            os.rename(new, dest)
        finally:
            shutil.rmtree(new, ignore_errors=True)
    return man


def install_package(zip_path, s, source="file"):
    """Extract + verify a package zip into the mods dir and register it. Returns the mod id."""
    man = unpack(zip_path, state.mod_dir)
    mid, ver = man["id"], man["version"]
    dest = state.mod_dir(mid, ver)
    old = s["installed"].get(mid)
    info = {"version": ver, "dir": dest, "name": man.get("name", mid)}
    if old and not old.get("linked"):                             # going down holds the mod there; going up releases it
        if newer(old["version"], ver) or old["version"] == ver and old.get("held"):
            info["held"] = True
    _register(s, mid, info)
    history.installed(mid, man.get("name", mid), old and old.get("version"), ver, source)
    return mid


def install_folder(folder, s):
    """Dev convenience: register an unpacked mod folder (mod.json inside) without copying it."""
    man = json.load(open(os.path.join(folder, "mod.json"), encoding="utf-8"))
    for f in man.get("files", []):
        p = os.path.join(folder, *f["path"].split("/"))
        if not os.path.isfile(p) or sha256_file(p).lower() != f["sha256"].lower():
            raise ValueError("file %s failed verification" % f["path"])
    if not _safe_id(man["id"]) or not safe_version(man["version"]):
        raise ValueError("bad mod id or version in %s" % folder)
    old = s["installed"].get(man["id"])
    history.installed(man["id"], man.get("name", man["id"]), old and old.get("version"), man["version"], "folder")
    _register(s, man["id"], {"version": man["version"], "dir": os.path.abspath(folder),
                             "name": man.get("name", man["id"]), "linked": True})
    return man["id"]


def _install_download(zip_path, s):
    try:
        return install_package(zip_path, s, "catalog")
    finally:
        os.remove(zip_path)             # the unpacked mod is all we need; don't keep a second copy


def install(spec, s, cfg=None):
    """spec: catalog mod id, direct URL of a package .zip, path to a package .zip, or path to an unpacked mod folder."""
    if os.path.isdir(spec):
        return install_folder(spec, s)
    if os.path.isfile(spec) and spec.lower().endswith(".zip"):
        return install_package(spec, s)
    if spec.lower().startswith(("http://", "https://", "file://")) and ".zip" in spec.lower():
        # a direct link to a package: no catalog checksum, but every file inside is still verified against mod.json
        name = os.path.basename(urllib.parse.urlparse(spec).path) or "package.zip"
        tmp = os.path.join(paths.sub("cache", "downloads"), name)
        download(spec, tmp, None, cfg)
        return _install_download(tmp, s)
    cat = fetch_catalog(cfg)
    ent = next((m for m in cat["mods"] if m["id"] == spec), None)
    if not ent:
        raise KeyError("mod %r not in catalog (%s)" % (spec, ", ".join(m["id"] for m in cat["mods"]) or "empty"))
    tmp = os.path.join(paths.sub("cache", "downloads"), "%s-%s.zip" % (ent["id"], ent["version"]))
    cfg2 = dict(cfg or paths.load_config())
    cfg2["auth"] = ent.get("_auth", cfg2.get("auth"))
    download(ent["package"]["url"], tmp, ent["package"].get("sha256"), cfg2)
    return _install_download(tmp, s)


def remove(mod_id, s):
    info = s["installed"].pop(mod_id, None)
    if mod_id in s["enabled"]:
        s["enabled"].remove(mod_id)
    s["options"].pop(mod_id, None)
    s.get("priority", {}).pop(mod_id, None)
    if info:
        if not info.get("linked"):
            shutil.rmtree(info["dir"], ignore_errors=True)
        for v in info.get("kept", []):
            shutil.rmtree(state.mod_dir(mod_id, v), ignore_errors=True)
        try:
            os.rmdir(os.path.join(state.mods_dir(), mod_id))     # only if nothing is left in it
        except OSError:
            pass
        history.removed(mod_id, info.get("name", mod_id), info.get("version"))


def _download_record(entry, mid, record, cfg):
    """Download one catalog record's package and check it holds that id and version. Returns the zip path."""
    key = record["version"]
    if not _safe_id(mid) or not safe_version(key):
        raise ValueError("bad mod id or version in the catalog: %r %r" % (mid, key))
    tmp = os.path.join(paths.sub("cache", "downloads"), "%s-%s.zip" % (mid, key))
    cfg = dict(cfg or paths.load_config())
    cfg["auth"] = entry.get("_auth", cfg.get("auth"))
    download(record["package"]["url"], tmp, record["package"].get("sha256"), cfg)
    try:
        with zipfile.ZipFile(tmp) as z:
            got = json.loads(z.read("mod.json").decode("utf-8"))
        if (got.get("id"), got.get("version")) != (mid, key):
            raise ValueError("the catalog's %s %s package holds %s %s" % (mid, key, got.get("id"), got.get("version")))
    except Exception:
        os.remove(tmp)
        raise
    return tmp


def install_record(s, entry, mid, record, cfg=None):
    """Download and install one particular version of a mod. entry: the mod's catalog entry; record: the entry
    itself or one of its "versions"."""
    tmp = _download_record(entry, mid, record, cfg)
    try:
        install_package(tmp, s, "catalog")
    finally:
        os.remove(tmp)


def fetch_to(entry, mid, record, dest, cfg=None):
    """Download one catalog record into `dest` WITHOUT installing it (a Meridian session's mods,
    meridian/docs/JOINING.md). Same checks as an install. Returns the manifest."""
    tmp = _download_record(entry, mid, record, cfg)
    try:
        return unpack(tmp, lambda _mid, _ver: dest)
    finally:
        os.remove(tmp)


# ---------------------------------------------------------------- choosing a version
def _read_manifest(folder):
    try:
        with open(os.path.join(folder, "mod.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def changelog(s, remote, mid):
    """{version: [change notes]} gathered from the catalog entry and every copy of the mod on this computer."""
    sources = [(remote.get(mid) or {}).get("changelog")]
    if mid in s["installed"]:
        sources += [c["manifest"].get("changelog") for c in choices(s, remote, mid) if c["where"] != "download"]
    found = {}
    for records in sources:
        for r in records if isinstance(records, list) else []:
            if isinstance(r, dict) and isinstance(r.get("version"), str) and isinstance(r.get("message"), str):
                messages = found.setdefault(r["version"], [])
                if r["message"] not in messages:
                    messages.append(r["message"])
    return found


def choices(s, remote, mid):
    """The versions an installed mod can be switched between, newest first. Each is a dict:
    key (what to pass to switch()), version, where ("current", "disk", "download" or "folder"), latest (the
    catalog's newest), size (bytes to download, else 0), manifest (what it depends on)."""
    info, entry = s["installed"][mid], remote.get(mid) or {}
    found = {}

    def add(ver, where, manifest, size=0, key=None):
        found.setdefault(key or ver, {"key": key or ver, "version": ver, "where": where, "size": size,
                                      "manifest": manifest or {}, "latest": ver == entry.get("version")})
    add(info["version"], "current", _read_manifest(info["dir"]))
    link = info.get("link")
    manifest = _read_manifest(link) if link and not info.get("linked") else None
    if manifest and safe_version(manifest.get("version")):
        add(manifest["version"], "folder", manifest, key=FOLDER)
    for v in info.get("kept", []):
        manifest = _read_manifest(state.mod_dir(mid, v))
        if manifest:
            add(v, "disk", manifest)
    for record in ([entry] if entry else []) + list(entry.get("versions") or []):
        if safe_version(record.get("version")) and record.get("package", {}).get("url"):
            add(record["version"], "download", record, record["package"].get("size", 0))
    return sorted(found.values(), key=lambda c: _version_key(c["version"]), reverse=True)


def switch(s, remote, mid, key, cfg=None):
    """Replace an installed mod with another of its choices(). Choosing anything but the newest holds the mod there:
    no update is offered until a newer one is chosen. Returns the version now installed."""
    if mid not in s["installed"]:
        raise KeyError("mod %r is not installed" % mid)
    options = choices(s, remote, mid)
    pick = next((c for c in options if c["key"] == key), None)
    if pick is None:
        raise KeyError("version %s of %s is not available (have: %s)" %
                       (key, mid, ", ".join(c["key"] for c in options)))
    if pick["where"] == "current":
        info = s["installed"][mid]
    elif pick["where"] == FOLDER:
        install_folder(s["installed"][mid]["link"], s)
        return s["installed"][mid]["version"]
    elif pick["where"] == "disk":
        folder = state.mod_dir(mid, key)
        for f in pick["manifest"].get("files", []):
            p = os.path.join(folder, *f["path"].split("/"))
            if not os.path.isfile(p) or sha256_file(p).lower() != f["sha256"].lower():
                raise ValueError("the kept copy of %s %s is damaged (%s)" % (mid, key, f["path"]))
        old = s["installed"][mid]
        name = pick["manifest"].get("name", mid)
        _register(s, mid, {"version": key, "dir": folder, "name": name})
        history.installed(mid, name, old["version"], key, "kept")
        info = s["installed"][mid]
    else:
        install_record(s, remote[mid], mid, pick["manifest"], cfg)
        info = s["installed"][mid]
    info.pop("held", None)
    if any(newer(c["version"], info["version"]) for c in options if c["where"] != FOLDER):
        info["held"] = True
    return info["version"]
