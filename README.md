![Splitgate Mod Manager](docs/banner.png)

# Splitgate Mod Manager

Installs and composes audio mods for Splitgate. Players: run `SplitgateModManager.exe` (Windows) or
`SplitgateModManager` (Linux; or `./run-linux.sh` from source). Same source for both: OS differences live in
`sgmm/osdep.py`; on Linux it finds native (apt), Flatpak or Snap Steam and the Proton prefix (`../docs/LINUX.md`).
Script mods get UE4SS automatically: the build carries one tested copy (`sgmm/ue4ss/`, see `sgmm/ue4ss.py`).
The game's Oodle-compressed paks are read by a built-in open-source decoder (`oodle-native/`, Rust) on both systems:
no Wine and no Oodle DLL needed.

```
python -m sgmm status                  # (from this folder) what's installed / patched / deployed
python -m sgmm patch                   # allow mod paks (reversible; known game builds only)
python -m sgmm install <id|zip|folder> # from the catalog, a package, or an unpacked mod folder
python -m sgmm options music --set match_minutes=10
python -m sgmm apply                   # compose all enabled mods -> deploy to the game
python -m sgmm steam-option            # the Steam launch option (applies mods on every Play)
python -m sgmm uninstall-all [--revert-exe]
```
Build: `python build.py` (needs Go, cargo and `pip install pyinstaller pycryptodome pillow`) builds for the system it
runs on: `dist/SplitgateModManager.exe` + `dist/sgmm.exe` on Windows, `dist/SplitgateModManager` on Linux (build that in
WSL). The program carries its notices and the GPL decoder's source inside it, so it is all you need to hand over on
Windows; for Linux also ship the `THIRD_PARTY_NOTICES.txt` beside it (it adds the bundled Ubuntu libraries).
Tests: `python -m unittest discover -s tests` (Linux: also in WSL; the GUI tests need `python3-tk`).
On Windows their windows open on a hidden desktop, so they don't interrupt you (`tests/quiet.py`; set
`SGMM_TEST_VISIBLE=1` to watch).
Data lives in `%LOCALAPPDATA%\SplitgateModManager` / `~/.local/share/SplitgateModManager` (override with `SGMM_HOME`).
Design: `../docs/ARCHITECTURE.md`. Mod format: `../docs/MOD_FORMAT.md`. Agents: `../CLAUDE.md`.

## Licence
The Splitgate Mod Manager is © 2026 Evan Minich, released under the **MIT licence** (`LICENSE`). You're welcome to use,
change and share it; keep the copyright notice and licence in your copies. Forks are welcome: if you build on it,
please link back to the original and consider contributing improvements upstream (a request, not a condition).

Exceptions: third-party parts keep their own licences, all listed with their texts in `THIRD_PARTY_NOTICES.txt` (written
by every build; the "i" beside the version number in the window, or `sgmm licenses`). The built-in Oodle decoder (`oodle-native/`, the separate
program `sgmm-oodle`) is **GPL-3.0-or-later** (`oodle-native/vendor/oozextract/LICENSING.md`); its source is inside
every build (save it from the "i" window, or `sgmm licenses --source <folder>`). The Splitgate artwork in `sgmm/assets/` (banner, map pictures, logo, app icon) belongs to 1047 Games and is
not covered by the MIT licence.

Splitgate is a trademark of 1047 Games. This is an unofficial fan project, not affiliated with or endorsed by 1047 Games.
