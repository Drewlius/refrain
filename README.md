# Refrain

A modern, local-first music library and player for Linux.

## Features

- **Formats:** mp3, m4a/aac, flac, ogg/vorbis, opus, wav (decoded by mpv/ffmpeg)
- **Library:** import folders without copying anything. A SQLite database
  (`~/.local/share/refrain/library.db`) points at your files where they live.
  Rescans are incremental and prune deleted files.
- **Playback:** mpv outputting to PipeWire, gapless, with shuffle and repeat
  (off / all / one).
- **Equalizer:** 10 bands (31 Hz to 16 kHz) plus preamp, presets, live apply,
  settings persisted. Runs in ffmpeg's filter graph inside mpv.
- **Tag editor:** title, artist, album, album artist, genre, year, track number.
  Writes are atomic: tags are edited on a temporary copy, verified by
  re-reading, and only then is the original replaced. A failure leaves the
  original file byte-for-byte untouched. Scanning never modifies files.
- **Desktop integration:** MPRIS2 (`org.mpris.MediaPlayer2.refrain`) so the
  KDE/GNOME media module and media keys control playback, plus a system tray
  icon. Closing the window minimizes to the tray; quit from the tray menu.
- **Theming:** follow the desktop session (light/dark) or pick Refrain Dark,
  Refrain Light, Catppuccin Mocha, or Nord.

## Requirements

- Python 3.11+
- mpv (libmpv) and ffmpeg
- PipeWire (or another mpv audio output; change `audio_output` in `player.py`)
- PyGObject (system package, used for MPRIS over D-Bus)

## Install / run

```sh
cd ~/Projects/MusicProject
python3 -m venv .venv
# PyGObject comes from the system, so enable system site packages:
sed -i 's/include-system-site-packages = false/include-system-site-packages = true/' .venv/pyvenv.cfg
.venv/bin/pip install -e '.[gui,dev]'
.venv/bin/refrain
```

Optional launcher integration:

```sh
mkdir -p ~/.local/share/applications
sed "s|Exec=refrain|Exec=$PWD/.venv/bin/refrain|" data/refrain.desktop \
  > ~/.local/share/applications/refrain.desktop
```

## Tests

```sh
.venv/bin/python -m pytest
```

Tests generate real audio files with ffmpeg and play them through mpv's null
output, so all formats and the EQ chain are exercised without needing speakers.

## Layout

```
src/refrain/
  library.py   SQLite library + folder scanner
  tags.py      tag reading, atomic verified tag writes
  player.py    mpv playback engine (PipeWire output)
  eq.py        10-band EQ + preamp filter-chain builder, presets
  mpris.py     MPRIS2 D-Bus service (Gio, own thread + main context)
  theme.py     palettes and QSS, system light/dark detection
  ui/          main window, EQ dialog, tag editor
```
