#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
BUILD="$ROOT/build/appimage"
VENV="$BUILD/venv"
TOOLS="$BUILD/tools"
APPDIR="$BUILD/AppDir"
PYINSTALLER_WORK="$BUILD/pyinstaller"
PYINSTALLER_DIST="$BUILD/dist"
ARCH=$(uname -m)
UV_VERSION=0.12.5

if [ "$ARCH" != "x86_64" ]; then
	printf 'This build script currently supports x86_64 only, not %s.\n' "$ARCH" >&2
	exit 1
fi
for command in curl python3 mpv ffmpeg sha256sum tar gio ldconfig readelf; do
	if ! command -v "$command" >/dev/null 2>&1; then
		printf 'Required build command not found: %s\n' "$command" >&2
		exit 1
	fi
done

elf_build_id() {
	LC_ALL=C readelf -n "$1" 2>/dev/null | awk '/Build ID:/ { print $3 }'
}

deduplicate_native_libraries() {
	local lib_dir private name shared target private_id shared_id
	local count=0

	lib_dir=$(readlink -f "$1")
	for private in "$lib_dir/refrain/_internal/"*.so*; do
		[[ -f "$private" && ! -L "$private" ]] || continue
		name=${private##*/}
		for shared in "$lib_dir/$name" "$lib_dir/$name".*; do
			[[ -f "$shared" ]] || continue
			target=$(readlink -f "$shared") || continue
			[[ "${target%/*}" == "$lib_dir" ]] || continue
			private_id=$(elf_build_id "$private") || continue
			shared_id=$(elf_build_id "$target") || continue
			[[ -n "$private_id" && "$private_id" == "$shared_id" ]] || continue

			ln -sfn "../../${target##*/}" "$private"
			count=$((count + 1))
			break
		done
	done
	printf 'Deduplicated %d bundled native libraries\n' "$count"
}

cd "$ROOT"
VERSION=$(PYTHONPATH=src python3 -c 'from refrain import __version__; print(__version__)')
OUTPUT="$ROOT/dist/Refrain-$VERSION-$ARCH.AppImage"
mkdir -p "$TOOLS" "$APPDIR/usr/lib" "$ROOT/dist"

if [ ! -x "$VENV/bin/python" ]; then
	printf 'Creating the isolated packaging environment\n'
	python3 -m venv --system-site-packages "$VENV"
fi
if [ ! -f "$VENV/.runtime-download-build" ]; then
	printf 'Installing the player, MCP server, Piper, and PyInstaller\n'
	"$VENV/bin/python" -m pip install --ignore-installed -e '.[mcp,tts]' pyinstaller
	touch "$VENV/.runtime-download-build"
fi
if ! "$VENV/bin/python" -c 'import gi' >/dev/null 2>&1; then
	printf 'Installing PyGObject into the packaging environment\n'
	"$VENV/bin/python" -m pip install 'PyGObject==3.50.0'
fi

LIBMPV=$(ldconfig -p | awk '/libmpv\.so\.2 .*x86-64/ && !found { print $NF; found=1 }')
if [ -z "$LIBMPV" ] || [ ! -e "$LIBMPV" ]; then
	printf 'libmpv.so.2 not found. Install mpv and its library first.\n' >&2
	exit 1
fi

LINUXDEPLOY="$TOOLS/linuxdeploy-$ARCH.AppImage"
APPIMAGETOOL="$TOOLS/appimagetool-$ARCH.AppImage"
if [ ! -x "$LINUXDEPLOY" ]; then
	curl -fL --retry 3 \
		'https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage' \
		-o "$LINUXDEPLOY"
	chmod +x "$LINUXDEPLOY"
fi
if [ ! -x "$APPIMAGETOOL" ]; then
	curl -fL --retry 3 \
		'https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage' \
		-o "$APPIMAGETOOL"
	chmod +x "$APPIMAGETOOL"
fi
UV="$TOOLS/uv"
if [ ! -x "$UV" ]; then
	curl -fL --retry 3 \
		"https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz" \
		-o "$TOOLS/uv.tar.gz"
	tar -xzf "$TOOLS/uv.tar.gz" -C "$TOOLS"
	cp "$TOOLS/uv-x86_64-unknown-linux-gnu/uv" "$UV"
	chmod +x "$UV"
fi

printf 'Building Refrain %s with PyInstaller\n' "$VERSION"
"$VENV/bin/pyinstaller" \
	--noconfirm \
	--clean \
	--distpath "$PYINSTALLER_DIST" \
	--workpath "$PYINSTALLER_WORK" \
	packaging/refrain.spec

if [ -d "$APPDIR" ]; then
	gio trash "$APPDIR" 2>/dev/null || rm -rf "$APPDIR"
fi
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/bin"
printf 'Bundling mpv, FFmpeg, and native libraries\n'
"$LINUXDEPLOY" --appimage-extract-and-run \
	--appdir "$APPDIR" \
	--exclude-library libcuda.so.1 \
	--executable "$(command -v mpv)" \
	--executable "$(command -v ffmpeg)" \
	--library "$(readlink -f "$LIBMPV")"
cp "$UV" "$APPDIR/usr/bin/uv"

cp -a "$PYINSTALLER_DIST/refrain" "$APPDIR/usr/lib/refrain"
deduplicate_native_libraries "$APPDIR/usr/lib"
ln -s ../lib/refrain/refrain "$APPDIR/usr/bin/refrain"

SPA_DIR=""
for candidate in /usr/lib/x86_64-linux-gnu/spa-0.2 /usr/lib/spa-0.2; do
	if [ -d "$candidate/support" ]; then
		SPA_DIR="$candidate"
		break
	fi
done
if [ -z "$SPA_DIR" ]; then
	printf 'PipeWire SPA plugin directory (spa-0.2) not found; install libspa-0.2-modules.\n' >&2
	exit 1
fi
cp -a "$SPA_DIR" "$APPDIR/usr/lib/spa-0.2"

PW_MODULE_DIR=""
for candidate in /usr/lib/x86_64-linux-gnu/pipewire-0.3 /usr/lib/pipewire-0.3; do
	if [ -f "$candidate/libpipewire-module-protocol-native.so" ]; then
		PW_MODULE_DIR="$candidate"
		break
	fi
done
if [ -z "$PW_MODULE_DIR" ]; then
	printf 'PipeWire module directory (pipewire-0.3) not found; install libpipewire-0.3-modules.\n' >&2
	exit 1
fi
cp -a "$PW_MODULE_DIR" "$APPDIR/usr/lib/pipewire-0.3"

cp packaging/AppRun "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"
mkdir -p "$APPDIR/usr/share/applications"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp data/refrain.desktop "$APPDIR/usr/share/applications/refrain.desktop"
mkdir -p "$APPDIR/usr/share/metainfo"
# appimagetool looks for <root desktop basename>.appdata.xml.
APP_ID=io.github.drewlius.refrain
cp data/refrain.metainfo.xml "$APPDIR/usr/share/metainfo/$APP_ID.appdata.xml"
cp src/refrain/refrain.svg "$APPDIR/usr/share/icons/hicolor/scalable/apps/refrain.svg"
ln -s usr/share/applications/refrain.desktop "$APPDIR/$APP_ID.desktop"
ln -s usr/share/icons/hicolor/scalable/apps/refrain.svg "$APPDIR/refrain.svg"
APPDIR="$APPDIR" QT_QPA_PLATFORM=offscreen "$VENV/bin/python" - <<'PY'
import os
from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

app = QApplication([])
root = Path(os.environ["APPDIR"])
pixmap = QIcon(str(root / "refrain.svg")).pixmap(256, 256)
assert not pixmap.isNull()
assert pixmap.save(str(root / "refrain.png"), "PNG")
PY
ln -s refrain.png "$APPDIR/.DirIcon"

mkdir -p "$APPDIR/usr/share/refrain"
{
	printf 'Refrain %s\n' "$VERSION"
	printf 'Architecture: %s\n' "$ARCH"
	if [ -r /etc/os-release ]; then
		# shellcheck source=/dev/null
		. /etc/os-release
		printf 'Build system: %s\n' "$PRETTY_NAME"
	fi
	ldd --version | sed -n '1p'
} >"$APPDIR/usr/share/refrain/build-info.txt"

# Validate locally so packaging does not depend on screenshots published on main.
if command -v appstreamcli >/dev/null; then
	appstreamcli validate-tree --no-net "$APPDIR"
fi
if command -v appstream-util >/dev/null; then
	appstream-util validate-relax --nonet "$APPDIR/usr/share/metainfo/$APP_ID.appdata.xml"
fi

printf 'Creating %s\n' "$OUTPUT"
if [ -f "$OUTPUT" ]; then
	gio trash "$OUTPUT" 2>/dev/null || rm -f "$OUTPUT"
fi
ARCH="$ARCH" "$APPIMAGETOOL" --appimage-extract-and-run \
	--no-appstream \
	-u "gh-releases-zsync|Drewlius|refrain|latest|Refrain-*x86_64.AppImage.zsync" \
	"$APPDIR" "$OUTPUT"
	
chmod +x "$OUTPUT"

if [ -f "$ROOT/$(basename "$OUTPUT").zsync" ]; then
	mv "$ROOT/$(basename "$OUTPUT").zsync" "$OUTPUT.zsync"
fi
(
	cd "$ROOT/dist"
	sha256sum "$(basename "$OUTPUT")" >"$(basename "$OUTPUT").sha256"
)
printf '\nBuilt: %s\n' "$OUTPUT"
