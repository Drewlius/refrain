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
- **Theming:** follow the desktop session (light/dark, updates live) or pick
  Refrain Dark, Refrain Light, Catppuccin Mocha, or Nord.
- **ListenBrainz scrobbling:** playing-now plus completed-listen submission
  (half the track or 4 minutes, whichever first). Add your user token in
  Settings; Verify Token checks it. Network runs off the UI thread.
- **Playlists:** create/rename/delete in the sidebar, add tracks from the
  track context menu, play them like any other view.
- **Play history:** every qualified listen (half the track or 4 minutes) is
  counted. A Plays column shows counts per track, with last-played time in
  the tooltip; agents get top_tracks and play_history MCP tools for
  building playlists from actual listening habits.
- **MCP server (`refrain-mcp`):** lets an AI search your library, create
  dynamic playlists, control playback, and (with espeak-ng installed) speak
  DJ-style announcements. Tools: search_tracks, library_stats, list_playlists,
  create_playlist, add_tracks_to_playlist, get_playlist, delete_playlist,
  playback_control, play_file, announce, playback_status, wait_for_track_end,
  play_playlist, play_tracks.
  play_playlist/play_tracks replace the app's queue via a local control
  socket (MPRIS cannot do that). wait_for_track_end blocks until a song is
  about to finish so DJ announcements land in the gap; announcements duck
  the music and restore the volume afterwards, and play with no extra
  window.
  Announcements use Reverb-TTS voice cloning when configured (Settings → DJ
  Voice): supply a 3–10 second reference clip and its transcript, pick a
  quality variant (int8 recommended), and every announcement speaks in that
  voice. The transcript must contain exactly the words spoken in the clip;
  a mismatch produces garbled output. Non-WAV references (m4a, aac, etc.)
  are converted automatically. Piper (en_US-ryan-high male voice in ~/.local/share/refrain/voices)
  is the default for new installs and the automatic fallback; espeak-ng is
  the last resort. REFRAIN_VOICE=<name> picks another Piper voice and
  REFRAIN_PITCH_SEMITONES tweaks its pitch (default -2, 0 disables).
  License note: Reverb's code is Apache 2.0, its weights are CC BY-NC 4.0
  (non-commercial, attribution: Software Mansion AI Labs). Publishing this
  app, including on GitHub, is fine; commercial use of the weights is not.

### MCP client config

```json
{
  "mcp": {
    "refrain": {
      "type": "local",
      "command": ["/home/slippy/Projects/MusicProject/.venv/bin/refrain-mcp"]
    }
  }
}
```

The app polls the database every few seconds, so playlists an AI creates
appear in the sidebar on their own.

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
