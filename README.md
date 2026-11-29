# Refrain

![Refrain hero banner](docs/refrain-hero.webp)

A modern, local-first music library and player for Linux, with a built-in MCP
server that lets your AI agent act as a local-only DJ. No cloud account, no
remote service. The agent talks to Refrain on your machine and your music never
leaves it.

## DJ mode (MCP)

This is the fun part. Refrain ships a small MCP server (`refrain-mcp`) that runs
entirely on your machine. Point an AI agent at it and it can search your
library, build playlists from what you actually listen to, take over the queue,
and talk over the music in a cloned voice.

Tools: `search_tracks`, `library_stats`, `list_playlists`, `create_playlist`,
`add_tracks_to_playlist`, `get_playlist`, `delete_playlist`, `top_tracks`,
`play_history`, `playback_control`, `play_file`, `play_playlist`, `play_tracks`,
`playback_status`, `wait_for_track_end`, `announce`.

A few details that matter:

- `play_playlist` and `play_tracks` replace the app's queue through a local
  control socket. Plain MPRIS Play only resumes what is already queued.
- `playback_status` reports the current track, position and seconds left.
- `wait_for_track_end` blocks until the song is about to finish, so an
  announcement lands in the gap instead of over the vocals.
- `announce` ducks the music to 25% while speaking, restores the volume after,
  and plays with no extra mpv window.

### Voices

- **Piper** is the default for new installs and the automatic fallback. The
  bundled preference is the male `en_US-ryan-high` voice in
  `~/.local/share/refrain/voices`.
- **Reverb-TTS** clones a voice from a short clip. Set it up under Settings →
  DJ Voice with a 3–10 second reference clip and its transcript, then pick a
  quality: int4 (fast), int8 (normal), fp16 (slow), fp32 (slowest). Non-WAV
  clips (m4a, aac, etc.) are converted to WAV automatically with ffmpeg. The
  transcript must contain *exactly* the words spoken in the clip, no more and
  no less. A mismatch produces garbled audio.
- **espeak-ng** is the last resort if neither of the above is available.
- `REFRAIN_VOICE=<name>` picks another Piper voice. `REFRAIN_PITCH_SEMITONES`
  adjusts its pitch (default -2, set 0 to disable). Neither affects Reverb
  clones.
- For a fun example voice, try a few seconds of an old radio broadcast, e.g.
  https://www.youtube.com/watch?v=E5M8NtRkBs0 (reference audio is not bundled;
  respect the source's license).
- License note: Reverb's code is Apache 2.0 and its weights are CC BY-NC 4.0
  (non-commercial, attribution: Software Mansion AI Labs). Publishing this app,
  including on GitHub, is fine. Commercial use of the weights is not.

### MCP client config

```json
{
  "mcp": {
    "refrain": {
      "type": "local",
      "command": ["/path/to/refrain/.venv/bin/refrain-mcp"]
    }
  }
}
```

The app polls the database every few seconds, so playlists an AI creates appear
in the sidebar on their own.

## Requirements

| Feature | Requires |
| --- | --- |
| Playing and importing music | Python 3.11+, mpv, ffmpeg |
| Media keys, KDE/GNOME media panel | PyGObject (system package) |
| DJ announcements | MCP server + agent config, and Piper, Reverb-TTS, or espeak-ng |

Everything past the first row is optional. Skip the DJ extras and the player
works normally, just without announcements. PipeWire is the default output;
change `audio_output` in `player.py` to use another mpv output.

<details>
<summary>Debian / Ubuntu</summary>

```sh
sudo apt install python3 python3-venv python3-gi gir1.2-glib-2.0 mpv ffmpeg espeak-ng
```

</details>

<details>
<summary>Arch Linux</summary>

```sh
sudo pacman -S python python-gobject mpv ffmpeg espeak-ng
```

</details>

## Features

- **Formats:** mp3, m4a/aac, flac, ogg/vorbis, opus, wav (decoded by mpv/ffmpeg).
- **Library:** import folders without copying anything. A SQLite database
  (`~/.local/share/refrain/library.db`) points at your files where they live.
  Rescans are incremental. There is no way to remove a track from the library
  yet; that is coming next.
- **Playback:** mpv sends audio through PipeWire to your output device.
- **Shuffle and repeat:** shuffle on or off, repeat off, all, or one.
- **Equalizer:** 10 bands (31 Hz to 16 kHz) plus preamp, presets, live apply,
  settings persisted. Runs in ffmpeg's filter graph inside mpv.
- **Tag editor:** change title, artist, album, album artist, genre, year and
  track number. Refrain writes to a temporary copy, checks the result, then
  swaps it in, so a failed write leaves your original file exactly as it was.
  Scanning never modifies files.
- **Built-in desktop integration:** KDE/GNOME media module support for
  controlling playback, and system tray integration so you can close the
  window without ending playback. Media keys work too (MPRIS2,
  `org.mpris.MediaPlayer2.refrain`).
- **Theming:** follows your desktop light/dark theme, or pick one of the custom
  themes: Refrain Dark, Refrain Light, Catppuccin Mocha, Nord.
- **Optional ListenBrainz scrobbling:** turn it on in Settings with a token
  from [ListenBrainz](https://listenbrainz.org/settings/). Refrain submits
  playing-now and completed listens (half the track or 4 minutes, whichever
  comes first) without blocking the UI.
- **Custom playlists:** create your own, or connect the MCP to your agent and
  ask the agent to create a playlist for you and optionally be your personal DJ.
- **Play history:** for your own curiosity, and to help your agent DJ curate
  playlists that suit you. A Plays column shows counts per track, with
  last-played time in the tooltip.

## Install / run

```sh
git clone <repo-url> refrain
cd refrain
python3 -m venv .venv
# PyGObject comes from the system, so enable system site packages:
sed -i 's/include-system-site-packages = false/include-system-site-packages = true/' .venv/pyvenv.cfg
.venv/bin/pip install -e '.[gui,mcp]'
.venv/bin/refrain
```

DJ announcements need all three pieces: the MCP server (already installed
above), the agent config from [MCP client config](#mcp-client-config), and at
least one voice engine. Without the agent connection nothing will speak:

```sh
.venv/bin/pip install -e '.[tts]'      # Piper
.venv/bin/pip install -e '.[reverb]'   # Reverb-TTS voice cloning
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
  tags.py      tag reading, verified tag writes
  player.py    mpv playback engine (PipeWire output)
  eq.py        10-band EQ + preamp filter-chain builder, presets
  mpris.py     MPRIS2 D-Bus service (Gio, own thread + main context)
  control.py   local Unix socket for agent-driven queue control
  tts.py       Piper / Reverb / espeak announcements
  mcp_server.py  MCP tools for library, playlists, DJ timing and playback
  theme.py     palettes and QSS, system light/dark detection
  ui/          main window, EQ dialog, tag editor
```
