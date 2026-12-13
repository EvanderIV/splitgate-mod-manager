#!/usr/bin/env bash
# Run the Splitgate Mod Manager from source on Linux (no build needed).
#
#   ./run-linux.sh              opens the window
#   ./run-linux.sh status       any sgmm command (status, apply, steam-option, ...)
#
# First run creates a private Python environment in .venv-linux/ (needs: sudo apt install python3-venv python3-tk).
# Nothing here needs root; the apt packages are yours to install.
set -e
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
venv="$here/.venv-linux"
if ! python3 -c "import tkinter" 2>/dev/null; then
    echo "Python's Tk is missing. Install it with:  sudo apt install python3-tk" >&2
    exit 1
fi
if [ ! -x "$venv/bin/python" ]; then
    python3 -m venv "$venv" || { echo "Install venv support with:  sudo apt install python3-venv" >&2; exit 1; }
    "$venv/bin/python" -m pip install --quiet pillow pycryptodome
fi
cd "$here"
exec "$venv/bin/python" sgmm_entry.py "$@"
