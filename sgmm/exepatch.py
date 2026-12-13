"""Disable UE4 pak-signature enforcement in the game exe (reversible, backed up, known builds only).

The game verifies a signature (.sig) for every pak, so any mod pak is rejected. Six places in the exe ask
"are pak signing keys valid?" and branch on the answer; replacing each `test al,al` (84 C0) with
`xor eax,eax` (31 C0) makes all of them take the "no signing keys" path, exactly like an unsigned build.
Only pak-signature handling changes. (Patching just one of the six crashes the pak precacher.)

Safety:
  * only builds whose SHA-256 is in KNOWN_BUILDS are patched, and the patch sites must contain exactly the
    expected bytes -- anything else (e.g. a game update) is refused;
  * the original exe is copied to the manager's backup dir first; revert restores the bytes;
  * Steam "Verify integrity of game files" also restores the original exe.
  * This is a tamper-check removal for a game whose anti-cheat was shut down (verified for the builds below);
    it must never be extended to bypass an active anti-cheat.
"""
import hashlib
import os
import shutil

from . import paths

# file offsets of the `84 C0` bytes (test al,al) right after each "signing keys valid?" delegate call
SITES = [0x1575CB0, 0x1575D7E, 0x1575DFE, 0x2C6713E, 0x2C6929A, 0x2C69C5C]
ORIG, PATCHED = bytes.fromhex("84c0"), bytes.fromhex("31c0")

# SHA-256 of the *unpatched* exe -> note. Verified: no anti-cheat active in these builds (docs/FINDINGS.md).
KNOWN_BUILDS = {
    "2f41c2a30ba4dec8b287949852782dfb1595fb72c0a7b165162d6ff18b03cd60": "Steam build 2025-12-22 (P2P, no anti-cheat)",
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def _read(path, off, n):
    with open(path, "rb") as f:
        f.seek(off)
        return f.read(n)


def state(exe):
    """'original' | 'patched' | 'partial' | 'unknown'"""
    cur = [_read(exe, o, 2) for o in SITES]
    if all(c == ORIG for c in cur):
        return "original"
    if all(c == PATCHED for c in cur):
        return "patched"
    if all(c in (ORIG, PATCHED) for c in cur):
        return "partial"
    return "unknown"


def backup_path(h):
    return os.path.join(paths.sub("backups", "exe"), "PortalWars-Win64-Shipping.%s.exe" % h[:12])


def status(exe):
    st = state(exe)
    info = {"state": st, "known_build": None, "backup": False}
    if st == "original":
        h = sha256(exe)
        info.update(sha256=h, known_build=KNOWN_BUILDS.get(h), backup=os.path.exists(backup_path(h)))
    elif st == "patched":
        info["backup"] = any(f.startswith("PortalWars-Win64-Shipping.") for f in os.listdir(paths.sub("backups", "exe")))
    return info


def apply(exe):
    st = state(exe)
    if st == "patched":
        return "already patched"
    if st not in ("original", "partial"):
        raise RuntimeError("the exe's bytes at the patch sites are not what this manager expects "
                           "(game update?). Refusing to patch.")
    if st == "original":
        h = sha256(exe)
        if h not in KNOWN_BUILDS:
            raise RuntimeError("unknown game build (SHA-256 %s...). The patch is only enabled for builds that were "
                               "checked to have no active anti-cheat." % h[:16])
        bp = backup_path(h)
        if not os.path.exists(bp):
            shutil.copy2(exe, bp)
    with open(exe, "r+b") as f:
        for o in SITES:
            f.seek(o)
            f.write(PATCHED)
    return "patched"


def revert(exe):
    st = state(exe)
    if st == "original":
        return "already original"
    if st not in ("patched", "partial"):
        raise RuntimeError("unrecognised exe bytes; restore with Steam 'Verify integrity of game files'")
    with open(exe, "r+b") as f:  # undo exactly the bytes we changed (works even without the backup)
        for o in SITES:
            f.seek(o)
            f.write(ORIG)
    return "reverted"
