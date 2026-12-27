"""Clean-machine Reverb-TTS verification for a built AppImage.

The AppImage hub test only proves the app starts. This script proves the
feature that matters most works on a machine that has never run Refrain:
it starts the player and MCP server with an isolated home, calls the
``announce`` tool, and checks that Reverb (not a fallback engine) actually
synthesised speech at full level. First run downloads the Reverb runtime
and model weights, so it needs network access and can take a while.

Usage:
    dbus-run-session -- python3 packaging/verify-reverb.py Refrain-1.1.0-x86_64.AppImage

Options:
    --variant NAME   Reverb model variant to load (default: int8, the
                     smallest download; use fp32 to reuse a desktop cache)
    --text TEXT      Sentence to synthesise
    --keep PATH      Use PATH as the isolated home instead of a temp dir
    --reference WAV --transcript TEXT
                     Clone this real voice clip instead of the generated
                     espeak reference. The default espeak reference proves
                     the pipeline works, but the output sounds robotic
                     because Reverb faithfully clones that robotic voice.
                     Use a real recording to judge voice quality.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

REFERENCE_TEXT = "The quick brown fox jumps over the lazy dog."


def fail(message):
    print(f"FAIL: {message}")
    return 1


def wav_peak(path):
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        width = handle.getsampwidth()
    if width != 2 or not frames:
        return 0.0
    peak = 0
    for index in range(0, len(frames) - 1, 2):
        value = int.from_bytes(frames[index : index + 2], "little", signed=True)
        peak = max(peak, abs(value))
    return peak / 32768.0


class McpClient:
    def __init__(self, command, env):
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )
        self.next_id = 0

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.next_id += 1
        request_id = self.next_id
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("MCP server closed the connection")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("id") == request_id:
                return message

    def call_tool(self, name, arguments):
        message = self.request("tools/call", {"name": name, "arguments": arguments})
        if "error" in message:
            raise RuntimeError(str(message["error"]))
        content = message["result"]["content"]
        return json.loads(content[0]["text"])

    def close(self):
        try:
            self.process.stdin.close()
        except Exception:
            pass
        try:
            self.process.wait(timeout=10)
        except Exception:
            self.process.kill()


def main():
    args = sys.argv[1:]
    variant = "int8"
    text = "Testing one, two, three. The DJ voice is working."
    keep = None
    reference_arg = None
    transcript_arg = None
    positional = []
    index = 0
    while index < len(args):
        if args[index] == "--variant":
            variant = args[index + 1]
            index += 2
        elif args[index] == "--text":
            text = args[index + 1]
            index += 2
        elif args[index] == "--keep":
            keep = args[index + 1]
            index += 2
        elif args[index] == "--reference":
            reference_arg = args[index + 1]
            index += 2
        elif args[index] == "--transcript":
            transcript_arg = args[index + 1]
            index += 2
        else:
            positional.append(args[index])
            index += 1
    if (reference_arg is None) != (transcript_arg is None):
        print("--reference and --transcript must be given together")
        return 2
    if len(positional) != 1:
        print(__doc__)
        return 2
    appimage = Path(positional[0]).resolve()
    if not appimage.is_file():
        return fail(f"AppImage not found: {appimage}")

    espeak = None
    for candidate in ("espeak-ng", "espeak"):
        from shutil import which

        espeak = which(candidate)
        if espeak:
            break
    if not espeak and not reference_arg:
        return fail("espeak-ng is required to generate the reference clip")

    if keep:
        home = Path(keep)
        home.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        home = Path(tempfile.mkdtemp(prefix="refrain-reverb-verify-"))
        cleanup = False
    config_home = home / "config"
    data_home = home / "share"
    cache_home = home / "cache"
    runtime_dir = home / "runtime"
    tmp_dir = home / "tmp"
    for directory in (config_home, data_home, cache_home, runtime_dir, tmp_dir):
        directory.mkdir(parents=True, exist_ok=True)
    runtime_dir.chmod(0o700)

    if reference_arg:
        reference = Path(reference_arg).resolve()
        reference_text = transcript_arg
        if not reference.is_file():
            return fail(f"reference clip not found: {reference}")
    else:
        reference = home / "reference.wav"
        reference_text = REFERENCE_TEXT
        subprocess.run([espeak, "-w", str(reference), REFERENCE_TEXT], check=True)

    # Force an isolated home so host XDG settings cannot leak into the test.
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(config_home)
    env["XDG_DATA_HOME"] = str(data_home)
    env["XDG_CACHE_HOME"] = str(cache_home)
    env["XDG_RUNTIME_DIR"] = str(runtime_dir)
    env["TMPDIR"] = str(tmp_dir)
    env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
    env["QT_QPA_PLATFORM"] = "offscreen"
    config_home = Path(config_home)

    config_dir = config_home / "Refrain"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "Refrain.conf").write_text(
        "[tts]\n"
        "engine=reverb\n"
        "pronunciations=\n"
        f"reverb\\reference={reference}\n"
        f"reverb\\transcript={reference_text}\n"
        "reverb\\language=en\n"
        f"reverb\\variant={variant}\n"
    )

    with subprocess.Popen([str(appimage)], env=env, start_new_session=True) as player:
        try:
            client = McpClient([str(appimage), "--mcp"], env)
            try:
                client.request(
                    "initialize",
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "verify-reverb", "version": "1.0"},
                    },
                )
                client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                deadline = time.monotonic() + 30
                while not (status := client.call_tool("app_status", {})).get("ready"):
                    if player.poll() is not None or time.monotonic() >= deadline:
                        return fail(f"Refrain did not become ready: {status}")
                    time.sleep(0.25)
                print("Refrain is ready; calling announce (first run downloads Reverb)...")
                started = time.time()
                result = client.call_tool("announce", {"text": text})
            finally:
                client.close()
        finally:
            try:
                os.killpg(player.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    if "error" in result:
        return fail(f"announce returned an error: {result['error']}")
    if result.get("engine") != "reverb":
        return fail(f"expected the reverb engine, got: {result}")
    duration = float(result.get("duration_s") or 0)
    if duration <= 0:
        return fail(f"announcement has no duration: {result}")

    candidates = [path for path in tmp_dir.glob("tmp*.wav") if path.stat().st_mtime >= started]
    if not candidates:
        return fail("no announcement WAV was produced")
    newest = max(candidates, key=lambda path: path.stat().st_mtime)
    peak = wav_peak(newest)
    if peak < 0.5:
        return fail(f"announcement WAV is too quiet (peak {peak:.2f}): {newest}")

    print(f"PASS: Reverb synthesised {duration:.1f}s of speech, peak {peak:.2f}")
    print(f"Isolated home kept at: {home}" if not cleanup else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
