# Setting up DJ announcements

Refrain can let your AI agent speak over your music. You need three things:
a text-to-speech engine, the MCP server running, and your agent connected to it.
Pick one engine below, then do the connection steps at the end.

## Piper (the default)

1. Install the package.

```sh
.venv/bin/pip install -e '.[tts]'
```

2. Make sure a Piper voice file is in `~/.local/share/refrain/voices`.
   The default voice is `en_US-ryan-high`.

3. (Optional) Set `REFRAIN_VOICE` to another voice name if you want to use it
   instead of the default.

4. Start the app.

```sh
.venv/bin/refrain
```

5. In your AI agent, call the `announce` MCP tool. The agent will speak using
   the Piper voice.

## Reverb-TTS voice cloning

1. Install the package.

```sh
.venv/bin/pip install -e '.[reverb]'
```

2. Open Settings → DJ Voice in the app.

3. Choose a 3 to 10 second audio clip as the reference clip. Any format ffmpeg
   can read works; the app converts it to WAV automatically.

4. Enter the exact transcript of the words spoken in that clip.
   The words must match exactly. Extra words or missing words will make the
   cloned voice sound garbled.

5. Pick a quality variant: int4 (fast), int8 (normal), fp16 (slow), or fp32
   (slowest). int8 is recommended.

6. Save the settings.

7. In your AI agent, call the `announce` MCP tool. The agent will speak using
   your cloned voice.

## espeak-ng (last resort)

1. Install the system package.

Debian/Ubuntu:

```sh
sudo apt install espeak-ng
```

Arch:

```sh
sudo pacman -S espeak-ng
```

2. Make sure `espeak-ng` is on your `PATH`.

3. Start the app.

```sh
.venv/bin/refrain
```

4. In your AI agent, call the `announce` MCP tool. The agent will speak using
   espeak-ng.

## Connect your AI agent to the MCP server

1. Start the MCP server process.

```sh
.venv/bin/refrain-mcp
```

2. Confirm it is running and listening on the local socket.

3. In your AI agent configuration, set the MCP command to the path of the
   `refrain-mcp` executable. For example:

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

4. Test the connection from the agent by calling a simple tool such as
   `list_playlists` or `announce`.

5. If the call succeeds, your agent can now make DJ announcements and control
   playback using the MCP tools.

When everything is set up, the agent can speak over your music without opening
any extra windows, and it ducks the music volume while talking so the voice
comes through clearly.
