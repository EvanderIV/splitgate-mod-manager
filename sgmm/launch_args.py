"""Extra command-line switches the game is started with, so players never have to edit Steam's launch options.

A mod asks for them in mod.json, optionally only while one of its bool options is on:

  "launch": {"args": [{"arg": "-NoStartupMovie", "when": "skip_intro_video"}]}

Mods are downloaded, and some game switches can run console commands, so a mod only gets switches listed in
APPROVED. The player's own `launch_args` setting is typed by them and is passed through as written.
Switches are collected from the enabled mods each time, so disabling a mod or its option drops its switch.
"""
from . import state

APPROVED = ("-NoStartupMovie",)
_APPROVED = {a.lower(): a for a in APPROVED}


def _from_mod(s, mod_id):
    """(approved switches, refused ones) that this mod currently asks for."""
    launch = state.manifest(s, mod_id).get("launch")
    asked = launch.get("args", []) if isinstance(launch, dict) else []
    if not isinstance(asked, list):
        return [], [repr(asked)]
    values = state.option_values(s, mod_id)
    good, bad = [], []
    for entry in asked:
        arg, when = (entry.get("arg"), entry.get("when")) if isinstance(entry, dict) else (entry, None)
        if not isinstance(arg, str) or arg.lower() not in _APPROVED or not (when is None or isinstance(when, str)):
            bad.append(repr(arg))
        elif when is None or values.get(when) is True:
            good.append(_APPROVED[arg.lower()])
    return good, bad


def collect(s, cfg):
    """(switches, warnings): the enabled mods' approved switches, then the player's own, without repeats."""
    found, warnings = [], []
    for mod_id in state.ranked(s, [m for m in s["enabled"] if m in s["installed"]]):
        try:
            good, bad = _from_mod(s, mod_id)
        except (RuntimeError, OSError, ValueError, AttributeError) as e:      # broken mod: it adds nothing
            warnings.append("%s: launch switches ignored (%s)" % (mod_id, e))
            continue
        found += good
        warnings += ["%s asks for a launch switch that is not approved, ignored: %s" % (mod_id, b) for b in bad]
    found += str(cfg.get("launch_args") or "").split()
    seen, out = set(), []
    for arg in found:
        if arg.lower() not in seen:
            seen.add(arg.lower())
            out.append(arg)
    return out, warnings


def extend(command, extra):
    """`command` plus the switches it does not already have."""
    present = {a.lower() for a in command}
    return list(command) + [a for a in extra if a.lower() not in present]
