# Licences of the libraries compiled into UE4SS.dll (UE4SS v4.0.0)

Downloaded 2026-11-29 from each project at the exact version UE4SS v4.0.0 pins (its `deps/third/CMakeLists.txt`,
`.gitmodules` and `deps/first`). Used by `../../tools/notices.py`.

| file | project | version pinned by UE4SS | licence |
|---|---|---|---|
| glfw.txt | github.com/glfw/glfw | 3.3.9 | Zlib |
| imgui.txt | github.com/ocornut/imgui | v1.92.1 | MIT |
| imguicolortextedit.txt | github.com/UE4SS-RE/ImGuiColorTextEdit | v1.2.0 | MIT |
| iconfontcppheaders.txt | github.com/juliettef/IconFontCppHeaders | main | Zlib |
| zydis.txt | github.com/zyantific/zydis | v4.1.1 | MIT |
| zycore.txt | github.com/zyantific/zycore-c | 0b2432ce (zydis v4.1.1's submodule) | MIT |
| polyhook2.txt | github.com/stevemk14ebr/PolyHook_2_0 | 298d5621 | MIT |
| raw_pdb.txt | github.com/MolecularMatters/raw_pdb | 8c6a7146 | BSD-2-Clause |
| fmt.txt | github.com/fmtlib/fmt | 11.2.0 | MIT (with optional exception) |
| tracy.txt | github.com/wolfpld/tracy | 37aff70d (v0.10) | BSD-3-Clause |
| glaze.txt | github.com/stephenberry/glaze | v6.4.0 | MIT |
| lua.txt | Lua 5.4 (UE4SS `deps/first/LuaRaw/LICENSE`) | v4.0.0 | MIT |
| droid_font_notice.txt | Droid Sans Fallback (UE4SS `deps/fonts/droid/NOTICE.txt`) | v4.0.0 | Apache-2.0 |

Credited by statement (no licence file to copy):
- **patternsleuth** (github.com/trumank/patternsleuth @ 1d90b02c): `Cargo.toml` declares `MIT OR Apache-2.0`, no licence
  file. Its own Rust dependencies are compiled in too; their licences are not listed yet (docs/LICENSES.md).
- **glad 0.1.36** generated OpenGL loader (UE4SS `deps/third/glad`): the glad project states generated code is public
  domain (or WTFPL / CC0, at the user's choice); no header in the file.
- **UEPseudo** (Re-UE4SS/UEPseudo @ 6f8683ff, UE4SS's own Unreal type definitions): the repository is not public
  (GitHub API 404), so its licence couldn't be checked. Open question (docs/LICENSES.md).

Not compiled in: `corrosion` (a CMake helper used only while building UE4SS).
