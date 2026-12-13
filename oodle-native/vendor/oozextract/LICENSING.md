# Licensing of this vendored copy of oozextract 0.5.7

Facts (checked 2026-11-28):

- oozextract's `Cargo.toml` declares `license = "MIT"`. The author (GitHub: lvlvllvlvllvlvl,
  https://github.com/lvlvllvlvllvlvl/oozextract) publishes **no LICENSE file and no copyright line**, neither in the
  crate nor in the repository (default branch `dev`).
- The repository describes itself as a **"rust port of ooz oodle decompressor"**, i.e. of powzix's ooz
  (https://github.com/powzix/ooz). ooz has no LICENSE file; its `kraken.cpp` carries:
  "Copyright (C) 2016, Powzix ... free software ... GNU General Public License ... version 3 of the License, or
  (at your option) any later version." (`bitknit.cpp` and `lzna.cpp` carry no header.)

Decision (conservative, not legal advice): because a port of GPL code is normally covered by the GPL, the program
built from this code, `sgmm-oodle` (`../../`), is distributed under **GPL-3.0-or-later**:
- the GPL text ships with every build (`mod-manager/licenses/GPL-3.0.txt`, inside THIRD_PARTY_NOTICES.txt);
- its complete source (this folder, `../../src`, `Cargo.toml`, `Cargo.lock`) ships with every build as
  `sgmm-oodle-source.zip`.
The Mod Manager talks to `sgmm-oodle` only through a pipe (separate process), so the manager itself is not a
derivative work and keeps its own licence.

Changes from the published crate are listed in `Cargo.toml` (removed build.rs, one Rust 1.75 compatibility patch).
If the author ever publishes a licence clarification, revisit this file.
