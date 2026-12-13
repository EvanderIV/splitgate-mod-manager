"""The player's side of a Meridian refusal: "to join this lobby, you need the following mods".

The Meridian script in the game writes a request file and runs `<manager> <command> <file>`:

    meridian-request 1
    mod<TAB>id<TAB>version

    meridian-plan         no window: writes <file>.plan (what would be installed) for the in-game pop-up
    meridian-session      "Download for this session and join": a lobby session (session.py), hot-loaded when
                          possible (<file>.ready), otherwise the quick restart
    meridian-keep         "Download and keep": the same, and the downloads stay installed, switched off, afterwards
    meridian-install      older name of meridian-keep
    meridian-end-session  the player left the lobby: drop the session, answer with <file>.ended
    meridian-prompt       the manager's own window asks, then does the same (when the game cannot show the pop-up)

The request started on SOMEONE ELSE'S computer (the host's), so it can only name mods: ids and versions are
checked, and everything downloaded comes from the player's own catalogs with the usual checksums. Nothing is
installed, and the game is not touched, unless the player presses the button.
"""
import os
import re
import time

from . import catalog, cli, deps, osdep, paths, session, state

GAME_EXE = osdep.GAME_EXE
MAX_MODS = 128


def parse_request(text):
    """[(id, version)], or ValueError."""
    lines = text.splitlines()
    if not lines or lines[0] != "meridian-request 1":
        raise ValueError("not a Meridian request")
    wanted = {}
    for line in lines[1:]:
        if not line:
            continue
        f = line.split("\t")
        if len(f) != 3 or f[0] != "mod" or not re.fullmatch(r"[a-z0-9_-]{1,64}", f[1]) \
                or len(f[2]) > 32 or not catalog.safe_version(f[2]):
            raise ValueError("bad line in the Meridian request")
        wanted[f[1]] = f[2]
        if len(wanted) > MAX_MODS:
            raise ValueError("the Meridian request names too many mods")
    return list(wanted.items())


def plan(s, remote, wanted):
    """What it takes to have `wanted`. Returns (steps, problems): steps in install order, each
    {"id", "name", "version", "size", "record" (catalog record to download, or None), "entry"};
    problems [(id, why)] for mods that cannot be provided."""
    steps, problems, roots = [], [], {}
    for mid, version in wanted:
        info, entry = s["installed"].get(mid), remote.get(mid)
        installed = deps.manifest_of(s, mid)
        if installed is not None and info["version"] == version:
            roots[mid] = installed
            if mid not in s["enabled"]:
                steps.append({"id": mid, "name": info.get("name", mid), "version": version, "size": 0,
                              "record": None, "entry": entry})
            continue
        if entry is None:
            problems.append((mid, "not in your catalogs"))
            continue
        record = next((r for r in [entry] + list(entry.get("versions") or []) if r.get("version") == version), None)
        if record is None:
            problems.append((mid, "version %s is not in your catalogs" % version))
            continue
        roots[mid] = record
        steps.append({"id": mid, "name": entry.get("name", mid), "version": version,
                      "size": record.get("package", {}).get("size", 0), "record": record, "entry": entry})
    needed = deps.plan(s, remote, roots)
    problems += needed.missing
    first = []
    for mid in needed.install:
        entry = remote[mid]
        first.append({"id": mid, "name": entry.get("name", mid), "version": entry["version"],
                      "size": entry.get("package", {}).get("size", 0), "record": entry, "entry": entry})
    for mid in needed.enable:
        info = s["installed"][mid]
        first.append({"id": mid, "name": info.get("name", mid), "version": info["version"], "size": 0,
                      "record": None, "entry": remote.get(mid)})
    return first + steps, problems


def _read_request(request):
    with open(request, encoding="utf-8") as f:
        return parse_request(f.read(65536))


def _plan_now(wanted, cfg, log):
    try:
        remote = {m["id"]: m for m in catalog.fetch_catalog(cfg)["mods"]}
    except Exception as e:
        remote = {}
        log("catalog not reachable (%s)" % e)
    return plan(state.load(), remote, wanted)


def write_plan(request, log):
    """meridian-plan. The request stays for meridian-install, which works it out again."""
    from .details import format_size

    def row(*fields):
        return "\t".join(re.sub(r"[\x00-\x1f\x7f]+", " ", str(f))[:120] for f in fields)
    lines = ["meridian-plan 1"]
    try:
        steps, problems = _plan_now(_read_request(request), paths.load_config(), log)
        lines += [row("step", x["name"], x["version"],
                      format_size(x["size"]) if x["record"] else "already installed") for x in steps]
        lines += [row("problem", mid, why) for mid, why in problems]
    except Exception as e:
        log("meridian plan failed: %s" % e)
        lines.append(row("error", e))
    with open(request + ".plan.tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines + ["end"]) + "\n")
    os.replace(request + ".plan.tmp", request + ".plan")
    return 0


def _clear_ready(request):
    try:
        os.remove(request + ".ready")
    except OSError:
        pass


def install(request, log, error=None, restart=None, keep=False):
    """meridian-session / meridian-keep: the player has already said yes. The mods become a lobby session
    (session.py); keep=True also keeps the downloads installed, switched off, when it ends."""
    try:
        wanted = _read_request(request)
        os.remove(request)
        cfg = paths.load_config()
        steps, problems = _plan_now(wanted, cfg, log)
        if problems:
            raise RuntimeError("cannot install: " + "; ".join("%s (%s)" % p for p in problems[:5]))
        _clear_ready(request)
        (restart or restart_with)(steps, cfg, log, ready=request + ".ready", keep=keep)
        return 0
    except Exception as e:
        log("meridian install failed: %s" % e)
        (error or _error)(str(e))
        return 1


def start_session(steps, cfg, log, keep):
    """Download what the steps need into a new lobby session (the player's own mod list is untouched)."""
    s = state.load()
    session.start(s, steps, cfg, keep, log)
    state.save(s)


def _drop_session(log):
    """Undo start_session after a failure: nothing kept, nothing left behind."""
    s = state.load()
    if session.active(s):
        s["session"]["keep"] = False
        session.end(s, log)
        state.save(s)


def game_running():
    return osdep.game_running()


def close_game(log, running=game_running, wait=time.sleep):
    """Ask the game to close, and force it only if it does not."""
    for force, seconds in ((False, 20), (True, 10)):
        if not running():
            return
        log("closing Splitgate%s..." % (" (forcing)" if force else ""))
        osdep.ask_game_to_close(force)
        for _ in range(seconds * 2):
            if not running():
                return
            wait(0.5)
    if running():
        raise RuntimeError("Splitgate would not close. Close it, then press Apply in the Mod Manager.")


READY_HEADER = "meridian-ready 1"
ENDED_HEADER = "meridian-ended 1"


def _write_lines(path, header, rows):
    """Write a small answer file for Meridian atomically. Rows are (kind, folder name checked by scripts._NAME)."""
    from . import scripts
    for _kind, name in rows:
        if not scripts._NAME.match(name):
            raise ValueError("bad script folder name %r" % name)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join([header] + ["%s\t%s" % r for r in rows] + ["end"]) + "\n")
    os.replace(path + ".tmp", path)


def hot_load(steps, game, log):
    """Tier 1 (meridian/docs/RESTART_AND_HOTLOAD.md): if every step's mod is made only of script mods that have a
    stub folder (scripts.py), put their files in place now, game running, and return the folder names Meridian must
    start, in install order (dependencies first). Otherwise None: the game has to restart. Call after the session
    was started (start_session)."""
    from . import compose, scripts
    if not game or scripts.mods_dir(game) is None:
        return None
    s = state.load()
    with session.applied(s) as eff:
        wanted = {x["id"] for x in steps}
        ops = [o for o in compose.active_ops(eff)[0] if o[0] in wanted]
        if any(op["op"] != "lua" for _mid, _dir, op in ops):
            return None                                 # anything in the pak needs a restart (tier 2 isn't built)
        root = scripts.mods_dir(game)
        for _mid, _dir, op in ops:
            mark = scripts._marker(os.path.join(root, str(op.get("name", "")))) if scripts._NAME.match(
                str(op.get("name", ""))) else None
            if not mark or mark.split(" ")[0] != scripts.STUB:
                return None                             # no stub: UE4SS wouldn't know the folder
        order = {x["id"]: i for i, x in enumerate(steps)}
        names = []
        for mid, mdir, op in sorted(ops, key=lambda o: order[o[0]]):
            name = scripts.fill(game, eff, mid, mdir, op)
            if name is None:                            # can't happen after the check above, but never half-start
                return None
            names.append(name)
            log("  %s: %s filled in for hot-loading" % (mid, name))
        scripts.refresh_modlists(eff)
    state.save(s)
    return names


def write_ready(path, names):
    """Tell Meridian (polling in the game) which script mods to start."""
    _write_lines(path, READY_HEADER, [("hot", n) for n in names])


def end_session(request, log, game=None):
    """meridian-end-session: the player left the lobby. Ends the session in the manager and, as far as the running
    game allows, takes its script mods out again: writes <request>.ended for Meridian, listing the folders to stop
    (UninstallMod) and the player's own ones to start again (RestartMod) because a session copy had replaced them.
    Audio stays in the deployed pak until the next launch, which applies without the session."""
    from . import scripts
    s = state.load()
    if not session.active(s):
        _write_lines(request + ".ended", ENDED_HEADER, [])
        return 0
    names = session.script_names(s)
    session.end(s, log)
    game = game or paths.find_game(paths.load_config())
    rows = [("stop", n) for n in names]
    if game and scripts.mods_dir(game):
        rows += [("start", n) for n in scripts.restub(game, s, names)]
        scripts.refresh_modlists(s)
    state.save(s)
    _write_lines(request + ".ended", ENDED_HEADER, rows)
    return 0


def restart_with(steps, cfg, log, close=close_game, prepare=None, deploy=None, apply=None, launch=None, hot=None,
                 ready=None, keep=False):
    """The join prompt's download buttons. The steps become a lobby session first (downloads into the session
    folder; the player's own mod list is untouched). Then, if the mods can be hot-loaded (tier 1), fill their
    stubs and write `ready` for Meridian: no restart. Otherwise the quick restart (tier 0): everything slow happens
    while the game still runs (compose into the manager's data folder: prepare); only then is the game closed, the
    prepared pak copied in (deploy, under a second) and the game started again; the launch apply that Steam's
    launcher triggers then skips the work (compose.mark_fresh) and keeps the session. Returns "hot" or "restart"."""
    prepare = prepare or (lambda: cli.do_prepare(log))
    deploy = deploy or (lambda: cli.do_deploy_prepared(log))
    apply = apply or (lambda: cli.do_apply(log))
    launch = launch or (lambda: osdep.start_game_via_steam(paths.APP_ID))
    hot = hot or (lambda: hot_load(steps, paths.find_game(cfg), log))
    start_session(steps, cfg, log, keep)               # download first: if it fails, the game was never closed
    if ready:
        try:
            names = hot()
        except Exception as e:
            log("hot-load failed (%s): restarting instead" % e)
            names = None
        if names is not None:
            write_ready(ready, names)
            log("hot-loaded without a restart: %s" % (", ".join(names) or "nothing to start"))
            return "hot"
    try:
        prepare()                                      # a conflict shows up here, before the game is closed
    except Exception:
        _drop_session(log)
        raise
    close(log)
    try:
        deploy()
    except Exception:
        _drop_session(log)
        apply()                                        # back to what worked
        raise
    launch()
    return "restart"


def _ask(steps, problems):
    """The popup. Returns "session", "keep" or None (cancelled)."""
    import tkinter as tk
    from tkinter import ttk

    from .details import format_size
    answer = {"choice": None}
    root = tk.Tk()
    root.title("Meridian")
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frame = ttk.Frame(root, padding=18)
    frame.grid()

    def label(text, **kw):
        ttk.Label(frame, text=text, wraplength=460, justify="left").grid(sticky="w", columnspan=2, **kw)

    label("To join this lobby, you need the following mods:")
    if steps:
        box = tk.Listbox(frame, width=70, height=min(10, len(steps)), activestyle="none")
        for step in steps:
            box.insert("end", "%s   v%s   %s" % (step["name"], step["version"],
                                                 format_size(step["size"]) if step["record"] else "already installed"))
        box.grid(columnspan=2, sticky="we")
    if problems:
        label("These cannot be installed, so you cannot join this lobby:", pady=(12, 4))
        for mid, why in problems[:10]:
            label("%s: %s" % (mid, why))
    else:
        label("They are only active while you're in this lobby (\"Download and keep\" also keeps them installed, "
              "switched off). Script mods start right away when they can; otherwise Splitgate closes and starts "
              "again. Only mods from your own catalogs are downloaded.", pady=(12, 0))

    def choose(choice):
        answer["choice"] = choice
        root.destroy()

    row = ttk.Frame(frame)
    row.grid(row=100, columnspan=2, sticky="e", pady=(16, 0))
    if not problems and steps:
        first = ttk.Button(row, text="Download for this session and join", command=lambda: choose("session"))
        first.pack(side="left")
        first.focus_set()
        root.bind("<Return>", lambda _e: choose("session"))
        ttk.Button(row, text="Download and keep", command=lambda: choose("keep")).pack(side="left", padx=(8, 0))
    ttk.Button(row, text="Cancel", command=root.destroy).pack(side="left", padx=(8, 0))
    root.mainloop()
    return answer["choice"]


def _error(text):
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Meridian", text, parent=root)
    root.destroy()


def prompt(request, log, ask=_ask, error=_error):
    try:
        wanted = _read_request(request)
        os.remove(request)                              # one request, one popup
        cfg = paths.load_config()
        steps, problems = _plan_now(wanted, cfg, log)
        choice = (steps or problems) and ask(steps, problems)
        if choice in ("session", "keep") and not problems:
            _clear_ready(request)
            restart_with(steps, cfg, log, ready=request + ".ready", keep=choice == "keep")
        return 0
    except Exception as e:
        log("meridian prompt failed: %s" % e)
        error(str(e))
        return 1
