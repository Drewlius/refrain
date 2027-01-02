# Setting up DJ announcements

Follow these steps in order. You need the Refrain app, one speech engine, and an AI agent connected to Refrain's MCP server. Reverb-TTS is recommended for the best voice, but Piper and espeak-ng also work.

All project commands below assume you are in the cloned repository directory.

## 1. Install Refrain

Install the system packages first.

Debian or Ubuntu:

```bash
sudo apt install git python3 python3-venv python3-gi gir1.2-glib-2.0 mpv ffmpeg pipewire wireplumber python3-pyside6
```

Arch Linux:

```bash
sudo pacman -S git python python-gobject mpv ffmpeg pipewire wireplumber pyside6
```

PipeWire must also be running. Most Linux desktops already have it. If you just installed it for the first time, log out and back in, then check `wpctl status` before continuing.

Clone and install Refrain:

```sh
git clone https://github.com/drewlius/refrain
cd ./refrain
./install.sh --with-reverb --with-piper
```

> You can choose either or both or none of `--with-reverb` and/or `--with-piper`
>> Further info below.

- The installer creates and configures `.venv`, installs the player and MCP
server, and verifies Python, PyGObject, PySide6, and libmpv. It handles the
required `include-system-site-packages` setting automatically.

- To install a speech engine at the same time, use one of these instead:

```bash
cd ./refrain
source .venv/bin/activate
./install.sh --with-piper
./install.sh --with-reverb
```

> `--with-piper` also downloads the default Ryan voice, so no separate model download is needed.

Start the app:

```bash
soure ./.venv/bin/activate
.venv/bin/refrain && deactivate
```

Use **Add Folder** to import your music before asking the agent to build a playlist. Keep Refrain running while using playback or DJ tools.

## 2. Choose one speech engine

### Reverb-TTS, recommended

Install the engine:

```bash
source ./.venv/bin/activate
./install.sh --with-reverb
```

In Refrain, open **Settings > DJ Voice**:

1. Set **Engine** to **Auto** or **Reverb-TTS voice clone**.
2. Choose approximately 10 seconds of clear reference audio.
3. Manually type its exact transcript in **Transcript**. Do not add or omit words. A mismatch produces garbled speech.
4. Select a model quality: int4 is fastest, int8 is the recommended default, fp16 is slower, and fp32 is slowest with the highest quality.
5. Save, then click **Test Voice**.

WAV is the native reference format. MP3, M4A, AAC, FLAC, Ogg, and Opus clips are converted automatically with ffmpeg.

The first run downloads the Reverb model weights from Hugging Face, so internet access is required once. Later announcements run locally. Test Voice reports downloading and loading as separate phases. Reverb's code is Apache 2.0. Its weights are CC BY-NC 4.0 and are not licensed for commercial use.

When **Reverb-TTS voice clone** is selected explicitly, a Reverb failure is shown instead of silently switching to Piper. **Auto** mode retains the fallback behavior.

### Piper

If you used `./install.sh --with-piper`, the engine and default Ryan voice are
already installed. Otherwise, install them with:

```sh
source .venv/bin/activate
.venv/bin/pip install -e '.[tts]'
mkdir -p ~/.local/share/refrain/voices
.venv/bin/python -m piper.download_voices \
  --download-dir ~/.local/share/refrain/voices \
  en_US-ryan-high
```

This downloads both the `.onnx` model and its `.onnx.json` configuration. Keep
both files in `~/.local/share/refrain/voices`.

In **Settings > DJ Voice**, select **Auto** or **Piper**. Choose any installed
voice from the **Piper voice** dropdown and adjust **Piper pitch** if desired.
Save, then click **Test Voice**. A pitch of `0` disables pitch adjustment.

To install another voice such as Joe, run the download command with
`en_US-joe-medium`, then reopen Settings and select it from the dropdown.
Every complete voice model in the voices directory appears automatically.

The GUI and MCP server share these settings. No environment variables or MCP
environment configuration are needed.

### espeak-ng

This needs no Python speech package. Install the system command:

Debian or Ubuntu:

```sh
sudo apt install espeak-ng
```

Arch Linux:

```sh
sudo pacman -S espeak-ng
```

In **Settings > DJ Voice**, select **espeak-ng**, save, and click **Test Voice**. Auto mode also falls back to espeak-ng when Reverb is not configured and no Piper model is installed.

## 3. Connect your AI agent

The agent starts `refrain-mcp` automatically over stdio. Do not start `refrain-mcp` yourself and do not wait for it to print a listening message. It is not a network server.

The Refrain app is separate and must be running. It creates the local control socket used for queue changes.

### OpenCode V2

The easiest setup is the CLI:

```sh
opencode mcp add refrain -- /absolute/path/to/refrain/.venv/bin/refrain-mcp
```

Add `--global` before the `--` if you want Refrain available in every project. Replace the example path with the real absolute path from your machine.

You can also merge this into `opencode.jsonc`. Global configuration lives at `~/.config/opencode/opencode.jsonc`.

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "refrain": {
        "type": "local",
        "command": ["/absolute/path/to/refrain/.venv/bin/refrain-mcp"],
        "disabled": false
      }
    }
  }
}
```

If you use the AppImage instead of a source build, use the AppImage file with `--mcp` as the command:

```json
"refrain": {
  "type": "local",
  "command": ["/home/you/Applications/Refrain-1.3.2-x86_64.AppImage", "--mcp"]
}
```

OpenCode reloads configuration changes automatically. Run `/reload` if the new server does not appear. Check its state with:

```sh
opencode mcp list
```

It should report `refrain` as connected.

### Other MCP clients

Register a local stdio server whose command is the absolute path to
`.venv/bin/refrain-mcp`, or the AppImage file followed by `--mcp`. Consult your client's documentation for its exact configuration format. Do not use an HTTP URL.

## 4. Test the connection

With Refrain running, Copy and paste this to your agent after configuring the MCP or ask the agent to configure the MCP if you are having trouble:

1. Call `list_playlists`.
2. Call `search_tracks` and show a few results.
3. Call `app_status` and confirm it reports ready.
4. Call `announce` with a short test sentence.

`list_playlists` and `search_tracks` only need the database. Playback, queue, volume ducking, and `playback_status` need the Refrain app running.

To check whether Refrain is ready, the agent can call `app_status`. To start music, use `play_playlist` or `play_tracks`. `playback_control` with `PlayPause` toggles the current playback.

For a one-off immediate interruption, the agent can call `announce`. Refrain ramps the music down, speaks, then restores the previous volume.

## Native queued announcements

For song introductions and track commentary, the agent should use `queue_announcement`. It returns immediately and Refrain handles the timing:

1. Use `search_tracks` or `get_playlist` to find the track IDs.
2. Call `queue_announcement` for each track before starting playback, including the first track. Refrain starts synthesis when each announcement is submitted.
3. Start the playlist with `play_playlist`, or start the tracks with `play_tracks`.
4. Sequential transitions use the stored WAVs: the current track ramps down to 25 percent, the announcement plays, then the next track ramps back up.

Submissions are generated in one isolated worker and stored for playback. If the first announcement is still generating, music waits and the announcement plays before the song. The worker exits after 15 idle seconds, fully releasing its VRAM. Immediate announcements and Test Voice also use one-shot workers. Unknown shuffle selections use the same volume envelope at track start. No agent waiting or polling is needed.

Each queued announcement plays once and is limited to 500 characters. Queue it again if it should play on a replay. Multiple announcements for the same track play in order. A waiting announcement only plays for its queued track.

Use `clear_announcements` to cancel all waiting announcements, or pass a track ID to clear only that track. Clearing does not interrupt an announcement already playing. The queue is in-memory and is lost when Refrain exits.

## Example DJ prompt

```text
Use the Refrain MCP tools to create a 10 song playlist with a consistent theme. Get its track IDs, then use queue_announcement to add a short introduction for every track. After queueing all introductions, start it with play_playlist. Refrain handles the announcement timing and volume ramps.
```

## Troubleshooting

- **The agent cannot see Refrain tools:** check the absolute command path, run `opencode mcp list`, and use `/reload`. For other clients, reconnect the MCP server after changing its configuration.
> For an agent application other than opencode you will have to use the documentation rovided by the app and the docmenttaion i provided to infeer how to configure the MCP for your specific app or you can just ask he agent to set it up for you.
- **A tool says "Is Refrain running?":** open Refrain or ask the agent to call `start_app`. Wait for `app_status` to report ready, then try again.
- **Reverb is not configured or announcements fail:** ask the agent to call `reverb_setup`. It reports what is missing and the exact setup steps, including the first-run runtime download.
- **Piper is unavailable:** confirm that both the `.onnx` and `.onnx.json` files for your selected voice are in `~/.local/share/refrain/voices`.
- **Reverb fails on its first run:** check your internet connection and disk space, then use **Test Voice** again after the model download finishes.
- **The wrong Piper voice speaks:** select the voice again in **Settings > DJ Voice** and save. The GUI and MCP server share that selection.
- **Announcements use old code after an update:** reconnect the MCP server. If an old `refrain-mcp` process remains, stop it and let the agent launch a new one.

If setup still fails, open an issue or email me. Please include any errors, your Linux distribution, and your Python version.
```
hello@drewdev.link
```
