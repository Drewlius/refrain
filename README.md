[![wakatime](https://wakatime.com/badge/github/Drewlius/refrain.svg)](https://wakatime.com/badge/github/Drewlius/refrain) ![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/Drewlius/refrain/total) [![AppImage](https://img.shields.io/badge/AppImage-available-blue.svg)](https://github.com/Drewlius/refrain/releases/latest)


# <div align=center>Refrain</div>
![Refrain hero banner](data/refrain-hero.png)
A modern, local-first music library and player for Linux, with a built-in MCP server that lets your AI agent act as a local DJ. The DJ Text-To-Speech engine runs on your machine.

---
## <div align=center>Requirements</div>
The player needs Python 3.12+, mpv, ffmpeg, PyGObject, Pyside6, PipeWire, and Wireplumber. DJ announcements are optional and need an MCP compatible agent-harness/app like opencode, codex, antigravity, etc. and one of the supported speech engines: `Reverb-TTS` (recommended), `Piper`, or `espeak-ng` (last-resort, robotic). All of which are are installed automatically and the hard parts configured for you. Minimal user setup required for Reverb-TTS engine.

<details>
<summary>Debian / Ubuntu</summary>

```sh
sudo apt install python3 python3-venv python3-gi gir1.2-glib-2.0 mpv ffmpeg python3-pyside6 
```

</details>

<details>
<summary>Arch Linux</summary>

```sh
sudo pacman -S python python-gobject mpv ffmpeg pipewire wireplumber 
```

</details>

## <div align=center>Installation</div>

### <div align=center>AppImage</div>

- Download the AppImage from the [latest Refrain release](https://github.com/Drewlius/refrain/releases/latest).

---

### <div align=center>CLI</div>
```bash
git clone https://github.com/Drewlius/refrain.git
cd refrain
./install.sh --with-reverb
.venv/bin/refrain
```

- Pick a voice engine (I recomend --with-reverb hardware permitting)

```sh
./install.sh --with-piper
./install.sh --with-reverb
```

- `--with-reverb` requires minimal manual setu. You must provide a clear audio voice clip for the voice, approx. 10s long. and a hand written transcriptoin of the words spoken in the audio file.
- `--with-piper` downloads a default voice: [Ryan](https://rhasspy.github.io/piper-samples/#en_US-ryan-high) (its decent enough).

#### Optional launcher integration:
```bash
mkdir -p ~/.local/share/applications
sed "s|Exec=refrain|Exec=$PWD/.venv/bin/refrain|" data/refrain.desktop \
  > ~/.local/share/applications/refrain.desktop
```

---

- On first launch, select **Add Folder** and import your music library. Files are not copied. The SQLite library at `~/.local/share/refrain/library.db` links to your files where they already exist.
- The `instal.sh` script creates and configures `.venv`, installs the player and bundled MCP server, then verifies Python, PyGObject, PySide6, and libmpv.
- To install the speech engine choose one of or both, I recommend `--with-reverb`:
- you can download both at the same time with `./install.sh --with-reverb --with-piper` However if hardware permits just install Reverb you will be more satisfied with that engine.
- See [the complete DJ setup guide](docs/dj-setup.md) for furrther guidance on the TTS, agent mcp configuration, testing, and troubleshooting.

---

![Refrain-Example](data/refrain-example.png)
![Refrain-Settings](data/refrain-settings.png)
![Refrain-equalizer](data/refrain-equalizer.png)
![Refrain-albulms](data/refrain-albums.png)
## <div align=center> DJ mode</div>
This is the fun part. Refrain ships a local MCP server (`refrain-mcp`). An AI agent can search your library, create playlists from your listening habits, control the queue, and speak DJ announcements with a Text-To-Speech voice.

### MCP configuration
- An easy way to set up for OpenCode:
> Depending on install method do one of the following.

#### For the AppImage

```bash
opencode mcp add refrain --global -- /absolute/path/to/refrain.AppImage --mcp
```

```jsonc
{
  "schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "refrain": {
        "type": "local",
        "codemode": true,
        "command": [
          "/absolute/path/to/AppImage/Refrain-1.3.2-x86_64.AppImage", "--mcp"
        ]
      }
    }
  }
}
```

#### For a "from source" build

```bash
opencode mcp add refrain --global -- /absolute/path/to/refrain/.venv/bin/refrain-mcp
```

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "refrain": {
        "type": "local",
        "command": ["/absolute/path/to/refrain/.venv/bin/refrain-mcp"],
        "disabled": false,
        "codemode": true
      }
    }
  }
}
```

- to reload OpenCode configuration Run `/reload` from within opencode, or `opencode reload` from a terminal. Then check `opencode mcp list`, or `/mcp` from within opencode, for connection status. You should see refrain in the MCP list if setup properly.
- You will need to manually edit the MCP configuration if you are not using OpenCode. Most apps use a similar MCP format.
- As long as your agent can have local mcp servers configured you should be able to get it to work.

---
### <div align=center>Voices</div>

#### Reverb-TTS (Recommended)

Install with `./install.sh --with-reverb`, then open, in the app **Settings > DJ Voice**. Supply approximately 10 seconds of clear reference audio, then manually type its exact transcript. Choose a model quality. int8 is recommended; use fp32 for
best quality. Save, then click **Test Voice**.

- Non-WAV clips are converted automatically with ffmpeg.
- The first run downloads model weights from Hugging Face, later announcements run locally.

#### Piper (Fallback if hardware cannot support Reverb-tts)
Install with `./install.sh --with-piper`. Our default voice: [Ryan](https://rhasspy.github.io/piper-samples/#en_US-ryan-high).Choose any installed voice and adjust pitch in **Settings > DJ Voice**.

#### espeak-ng (last resort)
Install the `espeak-ng` system package as a fallback. It works without a Python speech package but sounds robotic.

---
### MCP Tools
```text
search_tracks          list_playlists         app_status
create_playlist        add_tracks_to_playlist remove_tracks_from_playlist
get_playlist           delete_playlist        top_tracks
play_history           playback_control       play_playlist
play_tracks            playback_status        announce
queue_announcement     clear_announcements
```
---
## <div align=center>Features</div>

### Format Support
- **Extensions:** `.mp3`, `.m4a/aac`, `.mp4`, `.flac`, `.ogg/.vorbis`, `.oga`, `.opus`, and `.wav`.

### Library
Import folders without copying anything. The SQLite database links to your files where they already exist. Right-click a track and choose **Remove from Library** to remove its database entry without deleting the audio file. You can also prevent that track from being imported again during rescans.

### Playback
**MPV** sends audio through PipeWire to your output device.
- **Shuffle and repeat:** shuffle on or off, repeat off, all, or one.
- **Equalizer:** 10 bands from 31 Hz to 16 kHz plus preamp, presets, live apply, and persistent settings. The filter chain runs inside mpv.
- **Custom playlists:** create your own, or ask your agent to build them and act as your DJ.
- **Play history:** qualified listens update the Plays column and help your agent curate playlists around what you actually listen to. As well as scrobble to listenbrainz if you set that up.

### Tag editor
**Editable Tags:** `title`, `artist`, `album`, `album artist`, `genre`, `year`, and `track number`.
- **Implementation:** Refrain writes to a temporary copy, verifies it, then swaps it in. A failed write leaves the original file untouched.

### Built-in Desktop Integration
**KDE/GNOME** media module support, keyboard media key support, and system tray integration so you can close the window without ending playback.

### Theming
**Theme** can follow your desktop light/dark theme, or you can choose one of the themes listed below:
- `Refrain Dark`, `Refrain Light`, `Catppuccin Mocha`, or `Nord`.

### Optional ListenBrainz scrobblingMIT license
**ListenBrainz Scrobbling** can be enabled in Settings with a token from [ListenBrainz](https://listenbrainz.org/settings/). Refrain submits what's playing-now and completed listens after half the track or 4 minutes, whichever comes first. This is off by default.

---
## <div align=center>Tests</div>
Install the dev. dependencies and run the pytest's:

```sh
./install.sh --dev
.venv/bin/python -m pytest
```

- Tests generate real audio files with ffmpeg and play them through a null output, so playback and the equalizer are tested without firing your speakers.
- **Pytest** prints assertion failures and captured errors. Use `-vv` for verbose output and `--log-cli-level=INFO` shows live application logs while the test run.

---
## <div align=center>Layout</div>
```Directory you cloned into
./refrain/
  install.sh           first-run installer and dependency verification
  src/refrain/
    library.py         SQLite library, scanner, removals, and play history
    tags.py            tag reading and verified tag writes
    player.py          mpv playback engine with PipeWire output
    eq.py              10-band EQ and preamp filter-chain builder
    mpris.py           MPRIS2 D-Bus service
    control.py         local Unix socket for queue and refresh commands
    tts.py             Piper, Reverb, and espeak announcements
    mcp_server.py      MCP tools for library, playlists, playback, and DJ tools
    theme.py           palettes, QSS, and system light/dark detection
    ui/                main window, dialogs, and native announcement playback
  docs/dj-setup.md     complete DJ and MCP setup guide
```

---
## License
Refrain's code is available under the [MIT License](LICENSE). Dependencies and voice models keep their own licenses. In particular, Reverb-TTS weights are CC BY-NC 4.0 and cannot be used commercially.

---
#### <div align=center>Footnotes</div>
**Feel free to make any contributions to this project. I will review and likely merge them.**
- Hope you enjoy Refrain and the DJ integration.

If you have any issues with setup, open an issue report or email me with the error, your Linux distribution, and your Python version.

```email
hello@drewdev.link
```
---
