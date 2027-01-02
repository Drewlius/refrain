"""Text-to-speech for DJ announcements.

Engines, in preference order when set to "auto":
  1. Reverb-TTS (zero-shot voice cloning from a user-supplied reference clip)
  2. Piper (local neural voices, lightweight)
  3. espeak-ng (last resort)

Configuration lives in QSettings so both the GUI and the MCP server (separate
processes) see the same settings. Reverb code is Apache 2.0; its weights are
CC BY-NC 4.0 (non-commercial use with attribution).
"""

import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

log = logging.getLogger(__name__)

VOICES_DIR = (
    Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "refrain" / "voices"
)
# Preferred Piper voices, in order; the first one present on disk wins.
# Set REFRAIN_VOICE to a voice name to override.
VOICE_PREFERENCE = ["en_US-ryan-high", "en_US-joe-medium", "en_US-lessac-high"]


def _settings():
    from PySide6.QtCore import QSettings

    return QSettings("Refrain", "Refrain")


# ---------------------------------------------------------------------- config


def engine_choice():
    return _settings().value("tts/engine", "auto")


def reverb_config():
    s = _settings()
    return {
        "reference": s.value("tts/reverb/reference", ""),
        "transcript": s.value("tts/reverb/transcript", ""),
        "language": s.value("tts/reverb/language", "en"),
        "variant": s.value("tts/reverb/variant", "int8"),
    }


def reverb_configured():
    config = reverb_config()
    return bool(config["reference"] and config["transcript"].strip())


def reverb_quality_configured():
    """Whether a model quality is explicitly saved, rather than defaulted."""
    return _settings().contains("tts/reverb/variant")


REVERB_VARIANTS = ("int4", "int8", "fp16", "fp32")
TTS_ENGINES = ("auto", "reverb", "piper", "espeak")


def set_reverb_variant(variant):
    """Persist the Reverb model quality. Takes effect at the next synthesis."""
    return set_reverb_settings(variant=variant)["variant"]


def set_reverb_settings(variant=None, engine=None, reference=None, transcript=None):
    """Persist DJ voice settings the agent is allowed to change.

    Only the values given are written. Returns what changed. Takes effect
    at the next synthesis.
    """
    if variant is not None and variant not in REVERB_VARIANTS:
        raise ValueError(
            f"Unknown Reverb model quality: {variant}. Valid: {', '.join(REVERB_VARIANTS)}"
        )
    if engine is not None and engine not in TTS_ENGINES:
        raise ValueError(f"Unknown TTS engine: {engine}. Valid: {', '.join(TTS_ENGINES)}")
    changed = {}
    settings = _settings()
    if variant is not None:
        settings.setValue("tts/reverb/variant", variant)
        changed["variant"] = variant
    if engine is not None:
        settings.setValue("tts/engine", engine)
        changed["engine"] = engine
    if reference is not None:
        settings.setValue("tts/reverb/reference", reference)
        changed["reference"] = reference
    if transcript is not None:
        settings.setValue("tts/reverb/transcript", transcript)
        changed["transcript"] = transcript
    if not changed:
        raise ValueError("Nothing to change")
    settings.sync()
    return changed


# ---------------------------------------------------------------------- piper


def available_piper_voices():
    """Installed voice names with both a model and its JSON configuration."""
    return sorted(
        model.name[: -len(".onnx")]
        for model in VOICES_DIR.glob("*.onnx")
        if Path(f"{model}.json").is_file()
    )


def current_piper_voice():
    """GUI selection first, environment override second, then any installed voice."""
    installed = available_piper_voices()
    configured = _settings().value("tts/piper/voice", "")
    override = os.environ.get("REFRAIN_VOICE", "")
    for name in (configured, override, *VOICE_PREFERENCE, *installed):
        if name in installed:
            return name
    return configured or override or VOICE_PREFERENCE[0]


_piper_voice = None
_piper_voice_key = None
_piper_error = None


def piper_available():
    return current_piper_voice() in available_piper_voices()


def _load_piper():
    global _piper_voice, _piper_voice_key, _piper_error
    name = current_piper_voice()
    if _piper_voice_key == name:
        return _piper_voice
    _piper_voice_key = name
    _piper_voice = None
    try:
        from piper import PiperVoice

        _piper_voice = PiperVoice.load(str(VOICES_DIR / f"{name}.onnx"))
        _piper_error = None
    except Exception as exc:
        log.warning("Piper voice failed to load: %s", exc)
        _piper_error = exc
    return _piper_voice


def _piper_synthesize(text, wav_path):
    voice = _load_piper()
    if voice is None:
        raise RuntimeError(f"Piper unavailable: {_piper_error}")
    import wave

    with wave.open(wav_path, "wb") as wav_file:
        voice.synthesize_wav(text, wav_file)


# ---------------------------------------------------------------------- reverb

_reverb_tts = None
_reverb_model_key = None
_reverb_voice = None
_reverb_voice_key = None
_reverb_lock = threading.RLock()


def _report_status(callback, message):
    if callback is not None:
        callback(message)


def _reverb_snapshot(repository, revision, patterns, description, status):
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    options = {"revision": revision, "allow_patterns": patterns}
    try:
        return snapshot_download(repository, **options, local_files_only=True)
    except LocalEntryNotFoundError:
        _report_status(status, f"Downloading {description}…")
        return snapshot_download(repository, **options)


def _load_reverb(status=None):
    global _reverb_tts, _reverb_model_key, _reverb_voice, _reverb_voice_key
    variant = reverb_config()["variant"]
    settings = _settings()
    backend = settings.value("tts/reverb/backend", "auto")
    if _reverb_tts is not None and _reverb_model_key == (variant, backend):
        return _reverb_tts

    from .runtime import prepare_reverb, verify_device

    try:
        prepare_reverb(status=status, backend=backend)
        import torch

        device, description = verify_device(torch, backend)
    except Exception as exc:
        description = "Runtime unavailable"
        if backend != "cpu":
            description += ". Select CPU in DJ Voice to retry without acceleration."
        settings.setValue("tts/reverb/last_device", description)
        raise RuntimeError(f"{description} {exc}") from exc
    settings.setValue("tts/reverb/last_device", description)
    _report_status(status, f"Reverb: {description}")

    from reverb_tts import TTS
    from reverb_tts.tts import CODEC, CODEC_REVISION, REPOSITORY, REVISION

    patterns = [
        f"model/safetensors/{variant}/*",
        "model/tokenizer*",
        "model/chat_template.jinja",
    ]
    model_path = _reverb_snapshot(REPOSITORY, REVISION, patterns, "Reverb-TTS model", status)
    codec_path = _reverb_snapshot(CODEC, CODEC_REVISION, None, "Reverb-TTS audio codec", status)
    if _reverb_tts is not None:
        release_reverb()
    _report_status(status, "Loading Reverb-TTS model…")
    log.info("Loading Reverb-TTS weights (%s)", variant)
    _reverb_tts = TTS.from_pretrained(model_path, variant=variant, codec=codec_path, device=device)
    _reverb_model_key = (variant, backend)
    _reverb_voice = None
    _reverb_voice_key = None
    return _reverb_tts


def _reference_wav(reference):
    """Reverb reads audio via libsndfile, which rejects m4a/aac and some
    other containers. Convert any reference to a 24 kHz mono WAV, cached by
    path + modification time."""
    import hashlib

    source = Path(reference)
    if source.suffix.lower() == ".wav":
        return str(source)
    digest = hashlib.md5(f"{source}:{source.stat().st_mtime}".encode()).hexdigest()[:12]
    target = VOICES_DIR / f"reference-{digest}.wav"
    if not target.exists():
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-ar",
                "24000",
                "-ac",
                "1",
                str(target),
            ],
            check=True,
        )
    return str(target)


def _reverb_cloned_voice(tts):
    global _reverb_voice, _reverb_voice_key
    config = reverb_config()
    reference_wav = _reference_wav(config["reference"])
    key = (reference_wav, config["transcript"], config["language"])
    if _reverb_voice is None or _reverb_voice_key != key:
        _reverb_voice = tts.voice(reference_wav, config["transcript"], config["language"])
        _reverb_voice_key = key
    return _reverb_voice


def _reverb_synthesize(text, wav_path, status=None):
    import soundfile as sf

    with _reverb_lock:
        tts = _load_reverb(status=status)
        _report_status(status, "Preparing Reverb-TTS reference voice…")
        voice = _reverb_cloned_voice(tts)
        _report_status(status, "Generating speech with Reverb-TTS…")
        audio = tts.generate(text, voice, reverb_config()["language"])
        sf.write(wav_path, audio, tts.sample_rate)


def release_reverb():
    """Release the model and cached voice, then return unused CUDA memory."""
    global _reverb_tts, _reverb_model_key, _reverb_voice, _reverb_voice_key
    with _reverb_lock:
        if _reverb_tts is None and _reverb_voice is None:
            return
        _reverb_tts = None
        _reverb_model_key = None
        _reverb_voice = None
        _reverb_voice_key = None
        import gc

        gc.collect()
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()


# ---------------------------------------------------------------------- synthesis


def _explicit_reverb_error(exc):
    detail = str(exc)
    if "cuda" in detail.lower() or "hip error" in detail.lower():
        return RuntimeError(
            "Reverb-TTS could not use the GPU. Check GPU availability and free memory, "
            "or select CPU in DJ Voice. Refrain did not switch to Piper."
        )
    return RuntimeError(f"Reverb-TTS failed: {detail}. Refrain did not switch to Piper.")


def _pronunciations():
    """User pronunciation overrides from Settings, as {written: spoken}.

    Stored in ``tts/pronunciations`` as comma or semicolon separated
    ``written=spoken`` pairs, e.g. ``WRLD=World`` for stylised spellings
    that TTS engines would otherwise read letter by letter.
    """
    return parse_pronunciations(str(_settings().value("tts/pronunciations", "") or ""))


def parse_pronunciations(raw):
    """Parse ``WRLD=World, 2Pac=Two Pack`` style pronunciation entries."""
    pairs = {}
    for part in re.split(r"[,;\n]", raw):
        if "=" in part:
            written, spoken = part.split("=", 1)
            if written.strip() and spoken.strip():
                pairs[written.strip()] = spoken.strip()
    return pairs


def speakable_text(text, pronunciations=None):
    """Rewrite spellings using the user's pronunciation overrides."""
    if pronunciations is None:
        pronunciations = _pronunciations()
    for written, spoken in pronunciations.items():
        text = re.sub(rf"\b{re.escape(written)}\b", spoken, text, flags=re.IGNORECASE)
    return text


def synthesize(text, wav_path, engine=None, status=None):
    """Synthesize *text* into *wav_path*. Returns the engine actually used."""
    text = speakable_text(text[:500])
    requested = engine or engine_choice()
    engine = requested
    if engine == "auto":
        engine = "reverb" if reverb_configured() else "piper"
    if engine == "reverb":
        try:
            _reverb_synthesize(text, wav_path, status=status)
            return "reverb"
        except Exception as exc:
            if requested != "auto":
                log.warning("Reverb synthesis failed: %s", exc)
                raise _explicit_reverb_error(exc) from exc
            log.warning("Reverb synthesis failed, falling back to Piper: %s", exc)
            engine = "piper"
    if engine == "piper" and piper_available():
        _report_status(status, "Generating speech with Piper…")
        _piper_synthesize(text, wav_path)
        return "piper"
    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    if espeak:
        _report_status(status, "Generating speech with espeak-ng…")
        subprocess.run([espeak, "-w", wav_path, text], check=True)
        return "espeak"
    raise RuntimeError("No TTS engine available. Configure Reverb or install Piper/espeak-ng.")


def pitch_semitones():
    """GUI pitch setting, with the environment variable as a fallback."""
    configured = _settings().value("tts/piper/pitch", None)
    raw = configured if configured is not None else os.environ.get("REFRAIN_PITCH_SEMITONES", "-2")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return -2.0


def _apply_pitch(wav_path, semitones):
    """Shift pitch without changing duration, via ffmpeg's resample+atempo."""
    if not semitones or not shutil.which("ffmpeg"):
        return
    import wave

    with wave.open(wav_path, "rb") as w:
        rate = w.getframerate()
    factor = 2 ** (semitones / 12.0)
    shifted = wav_path + ".shifted.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            wav_path,
            "-af",
            f"asetrate={int(rate * factor)},aresample={rate},atempo={1 / factor:.5f}",
            shifted,
        ],
        check=True,
    )
    os.replace(shifted, wav_path)


def _normalize_wav(wav_path):
    """Scale a synthesized WAV so its peak sits near full scale.

    TTS engines, Reverb in particular, render far quieter than mastered
    music (peaks around 0.1-0.4 against music near 1.0), so announcements
    were buried even under ducked playback.
    """
    import soundfile as sf

    audio, rate = sf.read(wav_path)
    if audio.size == 0:
        return
    peak = abs(audio).max()
    if peak <= 0:
        return
    sf.write(wav_path, audio * (0.89 / peak), rate)


def synthesize_announcement(text, engine=None, status=None):
    """Synthesize and return (engine, wav_path, duration_seconds)."""
    import soundfile as sf

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav = tmp.name
    used = synthesize(text, wav, engine=engine, status=status)
    # Cloned voices should stay natural; pitch tweak is for Piper/espeak.
    if used != "reverb":
        _apply_pitch(wav, pitch_semitones())
    _normalize_wav(wav)
    audio, rate = sf.read(wav)
    import numpy as np

    silence = np.zeros((int(rate * 0.4), *audio.shape[1:]), dtype=audio.dtype)
    audio = np.concatenate([silence, audio])
    sf.write(wav, audio, rate)
    return used, wav, len(audio) / rate


_players = []


def play_wav(wav, volume=90):
    """Play a WAV through PipeWire with no window and no user mpv config."""
    # Reap finished players so they don't linger as zombies.
    for proc in _players:
        proc.poll()
    _players[:] = [p for p in _players if p.returncode is None]
    _players.append(
        subprocess.Popen(
            [
                "mpv",
                "--no-config",
                "--no-video",
                "--force-window=no",
                "--really-quiet",
                "--ao=pipewire",
                f"--volume={volume}",
                wav,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    )


def speak(text, engine=None, status=None, volume=90):
    """Synthesize in an isolated process and play through PipeWire."""
    from .tts_worker import isolated_announcement

    used, wav, _duration = isolated_announcement(text, engine=engine, status=status)
    _report_status(status, "Playing voice test…")
    play_wav(wav, volume=volume)
    return used
