# Setting up DJ announcements

Follow these steps in order. You need the Refrain app, one speech engine, and an
AI agent connected to Refrain's MCP server. Reverb-TTS is recommended for the
best voice, but Piper and espeak-ng also work.

All project commands below assume you are in the cloned repository directory.

## 1. Install Refrain

Install the system packages first.

Debian or Ubuntu:

```sh
sudo apt install git python3 python3-venv python3-gi gir1.2-glib-2.0 mpv ffmpeg pipewire wireplumber
```

Arch Linux:

```sh
sudo pacman -S git python python-gobject mpv ffmpeg pipewire wireplumber
```

PipeWire must also be running. Most Linux desktops already have it. If you
just installed it for the first time, log out and back in, then check
`wpctl status` before continuing.

Clone and install Refrain:

```sh
git clone <repo-url> refrain
cd refrain
python3 -m venv .venv
sed -i 's/include-system-site-packages = false/include-system-site-packages = true/' .venv/pyvenv.cfg
.venv/bin/pip install -e '.[gui,mcp]'
```

The `include-system-site-packages` change is required. PyGObject comes from the
system packages above, not from pip.

Start the app:

```sh
.venv/bin/refrain
```

Use **Add Folder** to import your music before asking the agent to build a
playlist. Keep Refrain running while using playback or DJ tools.

## 2. Choose one speech engine

### Reverb-TTS, recommended

Install the engine:

```sh
.venv/bin/pip install -e '.[reverb]'
```

In Refrain, open **Settings > DJ Voice**:

1. Set **Engine** to **Auto** or **Reverb-TTS voice clone**.
2. Choose a clear 3 to 10 second reference clip. About 10 seconds works well.
3. Enter the exact words spoken in that clip in **Transcript**. Do not add or
   omit words. A mismatch produces garbled speech.
4. Select a model quality: int4 is fastest, int8 is the recommended default,
   fp16 is slower, and fp32 is slowest with the highest quality.
5. Save, then click **Test Voice**.

WAV is the native reference format. MP3, M4A, AAC, FLAC, Ogg, and Opus clips
are converted automatically with ffmpeg.

The first generation downloads the Reverb model weights from Hugging Face, so
internet access is required once. Later announcements run locally. Reverb's
code is Apache 2.0. Its weights are CC BY-NC 4.0 and are not licensed for
commercial use.

### Piper

Install the engine:

```sh
.venv/bin/pip install -e '.[tts]'
```

Piper's Python package does not include a voice model. Download the default
Ryan voice with this command:

```sh
mkdir -p ~/.local/share/refrain/voices
.venv/bin/python -m piper.download_voices \
  --download-dir ~/.local/share/refrain/voices \
  en_US-ryan-high
```

This downloads both the `.onnx` model and its `.onnx.json` configuration. Keep
both files in `~/.local/share/refrain/voices`.

In **Settings > DJ Voice**, select **Auto** or **Piper**, save, and click
**Test Voice**.

To use Joe instead of Ryan, download `en_US-joe-medium` with the same command,
then set:

```sh
REFRAIN_VOICE=en_US-joe-medium
```

`REFRAIN_PITCH_SEMITONES` adjusts Piper's pitch. The default is `-2`; set it to
`0` to disable pitch adjustment. These variables do not affect Reverb.

The variables must be available to the process doing the speaking. For MCP
announcements, that is the `refrain-mcp` process started by your agent. The
OpenCode example below shows how to set them in the MCP configuration. For the
GUI's **Test Voice** button, set them when launching Refrain:

```sh
REFRAIN_VOICE=en_US-joe-medium .venv/bin/refrain
```

There is currently no Piper voice-name or pitch selector in the GUI.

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

In **Settings > DJ Voice**, select **espeak-ng**, save, and click **Test Voice**.
Auto mode also falls back to espeak-ng when Reverb is not configured and no
Piper model is installed.

## 3. Connect your AI agent

The agent starts `refrain-mcp` automatically over stdio. Do not start
`refrain-mcp` yourself and do not wait for it to print a listening message. It
is not a network server.

The Refrain app is separate and must be running. It creates the local control
socket used for queue changes.

### OpenCode V2

The easiest setup is the CLI:

```sh
opencode mcp add refrain -- /absolute/path/to/refrain/.venv/bin/refrain-mcp
```

Add `--global` before the `--` if you want Refrain available in every project.
Replace the example path with the real absolute path from your machine.

You can also merge this into `opencode.jsonc`. Global configuration lives at
`~/.config/opencode/opencode.jsonc`. Project configuration can live in the
project's `opencode.jsonc` file.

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

OpenCode V2 requires the server name under `mcp.servers`. Examples that put
`refrain` directly under `mcp` use the old V1 layout.

For a different Piper voice or pitch, add the environment values to the same
server entry:

```json
"environment": {
  "REFRAIN_VOICE": "en_US-joe-medium",
  "REFRAIN_PITCH_SEMITONES": "-2"
}
```

OpenCode reloads configuration changes automatically. Run `/reload` if the new
server does not appear. Check its state with:

```sh
opencode mcp list
```

It should report `refrain` as connected.

### Other MCP clients

Register a local stdio server whose command is the absolute path to
`.venv/bin/refrain-mcp`. Consult your client's documentation for its exact
configuration format. Do not use an HTTP URL.

## 4. Test the connection

With Refrain running, ask your agent to:

1. Call `list_playlists`.
2. Call `search_tracks` and show a few results.
3. Call `playback_status`.
4. Call `announce` with a short test sentence.

`list_playlists` and `search_tracks` only need the database. Playback, queue,
volume ducking, and `playback_status` need the Refrain app running.

To start music, the agent should use `play_playlist` or `play_tracks`.
`playback_control play` only resumes the existing queue.

For timed announcements, the agent should call `wait_for_track_end`, then
`announce`. The announcement ducks music to 25 percent and restores the
previous volume afterward. It does not open an mpv window.

## Example DJ prompt

```text
Use the Refrain MCP tools to create a 10 song playlist with a consistent theme.
Start it with play_playlist. Before each song ends, use wait_for_track_end and
then announce a short, fresh DJ-style transition that fits the music. Keep the
announcements concise and do not talk over the vocals.
```

## Troubleshooting

- **The agent cannot see Refrain tools:** check the absolute command path, run
  `opencode mcp list`, and use `/reload`. For other clients, reconnect the MCP
  server after changing its configuration.
- **A tool says "Is Refrain running?":** start `.venv/bin/refrain` and try
  again. The MCP process cannot replace the running GUI app.
- **Piper is unavailable:** confirm that both the `.onnx` and `.onnx.json`
  files for your selected voice are in `~/.local/share/refrain/voices`.
- **Reverb fails on its first run:** check your internet connection and disk
  space, then use **Test Voice** again after the model download finishes.
- **The wrong Piper voice speaks:** set `REFRAIN_VOICE` in the MCP server
  environment, not only in the shell that launched the GUI.
- **Announcements use old code after an update:** reconnect the MCP server. If
  an old `refrain-mcp` process remains, stop it and let the agent launch a new
  one.

If setup still fails, open an issue or email `hello@drewdev.link` with the
exact error and your Linux distribution.
