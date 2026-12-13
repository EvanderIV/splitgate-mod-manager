"""A mod's content hash: the fingerprint Meridian uses to name a mod across players (meridian/docs/JOINING.md).

A package's mod.json lists every other file with its size and SHA-256 (tools/make_package.py), and installing checks
every file against that list (catalog.install_package / install_folder). So hashing the manifest itself, in a fixed
form, covers the whole mod: the same package gives the same hash whether it was installed from a zip, linked from a
folder or downloaded from a catalog, and any changed file, op or version gives another.

The hash only ever NAMES a mod. Nothing is fetched by it: downloads come from the player's own catalogs, matched by id
and version, and must then hash to the same value.

Pure Python, no imports from the manager: tools/make_package.py uses this same file.
"""
import hashlib
import json

SHORT = 32          # hex characters sent between players (128 bits)


def canonical(manifest):
    """The manifest as bytes in one fixed form: sorted keys, no spaces, UTF-8."""
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def content_hash(manifest):
    """Full SHA-256 hex of a mod's manifest (which pins every file by its own SHA-256)."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        raise ValueError("a manifest with a \"files\" list is needed (packages made by tools/make_package.py)")
    return hashlib.sha256(canonical(manifest)).hexdigest()


def short(full_hash):
    """The part that travels between players."""
    return full_hash[:SHORT].lower()


def matches(full_hash, claimed):
    """Does a (possibly shortened) fingerprint from another player name this hash?"""
    claimed = str(claimed or "").lower()
    return len(claimed) >= SHORT and all(c in "0123456789abcdef" for c in claimed) \
        and full_hash.lower().startswith(claimed)
