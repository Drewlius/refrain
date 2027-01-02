#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
VENV="$ROOT/.venv"
EXTRAS="mcp"
WITH_PIPER=0
WITH_REVERB=0

usage() {
	cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --with-piper   Install Piper and download the default Ryan voice
  --with-reverb  Install Reverb-TTS and detect CUDA, ROCm or CPU
  --dev          Install test and lint dependencies
  -h, --help     Show this help

Run without options to install the player and MCP server.
Override detection with UV_TORCH_BACKEND=cpu or UV_TORCH_BACKEND=rocm7.2.
EOF
}

while [ "$#" -gt 0 ]; do
	case "$1" in
	--with-piper)
		EXTRAS="$EXTRAS,tts"
		WITH_PIPER=1
		;;
	--with-reverb)
		EXTRAS="$EXTRAS,reverb"
		WITH_REVERB=1
		;;
	--dev)
		EXTRAS="$EXTRAS,dev"
		;;
	-h | --help)
		usage
		exit 0
		;;
	*)
		printf 'Unknown option: %s\n\n' "$1" >&2
		usage >&2
		exit 2
		;;
	esac
	shift
done

print_system_help() {
	cat <<'EOF'

Install the required system packages first.

Debian / Ubuntu:
  sudo apt install python3 python3-venv python3-gi gir1.2-glib-2.0 mpv ffmpeg pipewire wireplumber

Arch Linux:
  sudo pacman -S python python-gobject mpv ffmpeg pipewire wireplumber

Python 3.11 or newer is required. Ubuntu 22.04 users need a newer Python.
EOF
}

if ! command -v python3 >/dev/null 2>&1; then
	printf 'Python 3 is not installed.\n' >&2
	print_system_help >&2
	exit 1
fi

if ! python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
	printf 'Python 3.11 or newer is required.\n' >&2
	print_system_help >&2
	exit 1
fi

MISSING=0
for command in mpv ffmpeg; do
	if ! command -v "$command" >/dev/null 2>&1; then
		printf 'Missing system command: %s\n' "$command" >&2
		MISSING=1
	fi
done

if ! python3 -c 'import gi' >/dev/null 2>&1; then
	printf 'Missing system package: PyGObject (python3-gi or python-gobject)\n' >&2
	MISSING=1
fi

if [ "$MISSING" -ne 0 ]; then
	print_system_help >&2
	exit 1
fi

if ! command -v wpctl >/dev/null 2>&1 || ! wpctl status >/dev/null 2>&1; then
	printf 'Warning: PipeWire is not running. Audio playback may fail until it is started.\n' >&2
fi

printf 'Creating virtual environment in %s\n' "$VENV"
python3 -m venv "$VENV"

CFG="$VENV/pyvenv.cfg"
if grep -q '^include-system-site-packages' "$CFG"; then
	sed -i 's/^include-system-site-packages = .*/include-system-site-packages = true/' "$CFG"
else
	printf 'include-system-site-packages = true\n' >>"$CFG"
fi

cd "$ROOT"
if ! "$VENV/bin/python" -c 'from PySide6.QtWidgets import QApplication' >/dev/null 2>&1; then
	printf 'System PySide6 is missing or broken. Installing a private copy in the venv.\n'
	"$VENV/bin/python" -m pip install --ignore-installed 'PySide6>=6.6'
fi

printf 'Installing Refrain with extras: %s\n' "$EXTRAS"
if [ "$WITH_REVERB" -eq 1 ]; then
	BACKEND=${UV_TORCH_BACKEND:-auto}
	UV=$(command -v uv || true)
	if [ -z "$UV" ]; then
		"$VENV/bin/python" -m pip install 'uv>=0.12.5'
		UV="$VENV/bin/uv"
	fi
	printf 'Selecting PyTorch for Reverb (backend: %s)\n' "$BACKEND"
	PYTHONPATH="$ROOT/src" "$VENV/bin/python" scripts/install-reverb.py "$UV" "$BACKEND" "$EXTRAS"
else
	"$VENV/bin/python" -m pip install -e ".[$EXTRAS]"
fi

DATA_HOME=${XDG_DATA_HOME:-"$HOME/.local/share"}
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
APPLICATIONS_DIR="$DATA_HOME/applications"
printf 'Installing the application launcher and icon\n'
mkdir -p "$ICON_DIR" "$APPLICATIONS_DIR"
cp "$ROOT/src/refrain/refrain.svg" "$ICON_DIR/refrain.svg"
sed "s|^Exec=refrain|Exec=$VENV/bin/refrain|" \
	"$ROOT/data/refrain.desktop" >"$APPLICATIONS_DIR/refrain.desktop"
if [ ! -f "$DATA_HOME/icons/hicolor/index.theme" ]; then
	cat >"$DATA_HOME/icons/hicolor/index.theme" <<'EOF'
[Icon Theme]
Name=Hicolor
Comment=Fallback icon theme
Directories=scalable/apps

[scalable/apps]
Size=64
Type=Scalable
EOF
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
	gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
	update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi

if [ "$WITH_PIPER" -eq 1 ]; then
	VOICES="$DATA_HOME/refrain/voices"
	printf 'Downloading the default Piper voice to %s\n' "$VOICES"
	mkdir -p "$VOICES"
	"$VENV/bin/python" -m piper.download_voices \
		--download-dir "$VOICES" \
		en_US-ryan-high
fi

printf 'Verifying the installation\n'
"$VENV/bin/python" - <<'PY'
import gi
from PySide6.QtWidgets import QApplication
from refrain.player import Player

player = Player(audio_output="null")
player.close()
print("Python, PyGObject, PySide6, and libmpv are working")
PY

printf '\nRefrain is installed. Start it with:\n\nsource '$VENV'/bin/activate %s\n'"$VENV/bin/refrain"
if [ "$WITH_REVERB" -eq 1 ]; then
	printf '\n\nConfigure Reverb in Settings > DJ Voice. The first test downloads its model.\n'
fi
printf 'DJ setup guide: %s\n' "$ROOT/docs/dj-setup.md"
