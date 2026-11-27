"""Text-to-speech for DJ announcements.

Prefers Piper (local neural voices, offline) and falls back to espeak-ng.
The Piper voice is loaded once and reused.
"""

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

VOICES_DIR = (
    Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "refrain" / "voices"
)
DEFAULT_VOICE = "en_US-lessac-high"

_voice = None
_voice_error = None


def piper_available():
    return (VOICES_DIR / f"{DEFAULT_VOICE}.onnx").is_file()


def _load_voice():
    global _voice, _voice_error
    if _voice is not None or _voice_error is not None:
        return _voice
    try:
        from piper import PiperVoice

        _voice = PiperVoice.load(str(VOICES_DIR / f"{DEFAULT_VOICE}.onnx"))
    except Exception as exc:
        log.warning("Piper voice failed to load: %s", exc)
        _voice_error = exc
    return _voice


def synthesize(text, wav_path):
    """Synthesize *text* into *wav_path*. Returns the engine used."""
    text = text[:500]
    if piper_available():
        voice = _load_voice()
        if voice is not None:
            import wave

            with wave.open(wav_path, "wb") as wav_file:
                voice.synthesize_wav(text, wav_file)
            return "piper"
    engine = shutil.which("espeak-ng") or shutil.which("espeak")
    if engine:
        subprocess.run([engine, "-w", wav_path, text], check=True)
        return "espeak"
    raise RuntimeError("No TTS engine available. Install piper-tts and a voice, or espeak-ng.")


def speak(text):
    """Synthesize and play *text* through PipeWire. Returns the engine used."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav = tmp.name
    engine = synthesize(text, wav)
    subprocess.Popen(
        ["mpv", "--no-video", "--ao=pipewire", "--volume=90", wav],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return engine
