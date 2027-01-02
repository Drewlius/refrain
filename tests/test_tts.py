"""Piper voice selection and settings tests."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from refrain import tts


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value


def install_voice(directory, name):
    (directory / f"{name}.onnx").touch()
    (directory / f"{name}.onnx.json").touch()


def test_parse_pronunciations_accepts_commas_and_semicolons():
    assert tts.parse_pronunciations("WRLD=World, 2Pac=Two Pack; AC-DC=Ay See Dee See") == {
        "WRLD": "World",
        "2Pac": "Two Pack",
        "AC-DC": "Ay See Dee See",
    }
    assert tts.parse_pronunciations("") == {}
    assert tts.parse_pronunciations("no equals sign") == {}


def test_speakable_text_uses_user_pronunciations():
    pairs = {"WRLD": "World"}
    assert tts.speakable_text("Coming up, Wishing Well by Juice WRLD.", pairs) == (
        "Coming up, Wishing Well by Juice World."
    )
    assert tts.speakable_text("A normal sentence.", pairs) == "A normal sentence."
    assert tts.speakable_text("Juice WRLD.", {}) == "Juice WRLD."


def test_normalize_wav_brings_quiet_speech_near_full_scale(tmp_path):
    import numpy as np
    import soundfile as sf

    wav = tmp_path / "quiet.wav"
    quiet = (0.1 * np.sin(np.linspace(0, 440 * 2 * np.pi, 24000))).astype("float32")
    sf.write(str(wav), quiet, 24000)
    tts._normalize_wav(str(wav))
    audio, rate = sf.read(str(wav))
    assert rate == 24000
    assert abs(audio).max() == pytest.approx(0.89, abs=0.01)


def test_available_piper_voices_require_model_and_config(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "VOICES_DIR", tmp_path)
    install_voice(tmp_path, "en_US-joe-medium")
    install_voice(tmp_path, "en_US-ryan-high")
    (tmp_path / "incomplete.onnx").touch()

    assert tts.available_piper_voices() == ["en_US-joe-medium", "en_US-ryan-high"]


def test_gui_voice_selection_overrides_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "VOICES_DIR", tmp_path)
    install_voice(tmp_path, "en_US-joe-medium")
    install_voice(tmp_path, "en_US-ryan-high")
    monkeypatch.setenv("REFRAIN_VOICE", "en_US-ryan-high")
    settings = FakeSettings({"tts/piper/voice": "en_US-joe-medium"})
    monkeypatch.setattr(tts, "_settings", lambda: settings)

    assert tts.current_piper_voice() == "en_US-joe-medium"


def test_pitch_uses_gui_setting_then_environment(monkeypatch):
    settings = FakeSettings()
    monkeypatch.setattr(tts, "_settings", lambda: settings)
    monkeypatch.setenv("REFRAIN_PITCH_SEMITONES", "-4")
    assert tts.pitch_semitones() == -4.0

    settings.values["tts/piper/pitch"] = 1.5
    assert tts.pitch_semitones() == 1.5


def test_piper_reloads_when_gui_voice_changes(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "VOICES_DIR", tmp_path)
    install_voice(tmp_path, "en_US-joe-medium")
    install_voice(tmp_path, "en_US-ryan-high")
    settings = FakeSettings({"tts/piper/voice": "en_US-ryan-high"})
    monkeypatch.setattr(tts, "_settings", lambda: settings)
    monkeypatch.setattr(tts, "_piper_voice_key", None)
    fake_piper = SimpleNamespace(PiperVoice=SimpleNamespace(load=lambda path: Path(path).stem))
    monkeypatch.setitem(sys.modules, "piper", fake_piper)

    assert tts._load_piper() == "en_US-ryan-high"
    settings.values["tts/piper/voice"] = "en_US-joe-medium"
    assert tts._load_piper() == "en_US-joe-medium"


def test_explicit_reverb_failure_never_uses_piper(monkeypatch, tmp_path):
    settings = FakeSettings({"tts/engine": "reverb"})
    monkeypatch.setattr(tts, "_settings", lambda: settings)
    monkeypatch.setattr(tts, "piper_available", lambda: True)
    monkeypatch.setattr(
        tts,
        "_reverb_synthesize",
        lambda text, path, status=None: (_ for _ in ()).throw(RuntimeError("CUDA out of memory")),
    )
    piper_called = []
    monkeypatch.setattr(tts, "_piper_synthesize", lambda text, path: piper_called.append(text))

    with pytest.raises(RuntimeError, match="Reverb-TTS"):
        tts.synthesize("Use the selected voice", str(tmp_path / "voice.wav"))
    assert piper_called == []


def test_auto_reverb_failure_still_falls_back(monkeypatch, tmp_path):
    settings = FakeSettings({"tts/engine": "auto", "tts/reverb/reference": "ref.wav"})
    settings.values["tts/reverb/transcript"] = "reference words"
    monkeypatch.setattr(tts, "_settings", lambda: settings)
    monkeypatch.setattr(tts, "piper_available", lambda: True)
    monkeypatch.setattr(
        tts,
        "_reverb_synthesize",
        lambda text, path, status=None: (_ for _ in ()).throw(RuntimeError("CUDA out of memory")),
    )
    monkeypatch.setattr(tts, "_piper_synthesize", lambda text, path: Path(path).touch())

    assert tts.synthesize("Fallback is allowed", str(tmp_path / "voice.wav")) == "piper"


def test_reverb_download_and_cached_status_are_distinct(monkeypatch):
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError

    def missing_locally(repository, **options):
        if options.get("local_files_only"):
            raise LocalEntryNotFoundError("not cached")
        return "/tmp/downloaded-model"

    monkeypatch.setattr(huggingface_hub, "snapshot_download", missing_locally)
    statuses = []
    assert tts._reverb_snapshot("repo", "v1", None, "Reverb-TTS model", statuses.append)
    assert statuses == ["Downloading Reverb-TTS model…"]

    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda repo, **options: "/tmp/model")
    statuses = []
    assert tts._reverb_snapshot("repo", "v1", None, "Reverb-TTS model", statuses.append)
    assert statuses == []


def test_successful_reverb_model_load_is_cached(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setattr("refrain.runtime.verify_device", lambda *args: ("cuda", "ROCm"))
    settings = FakeSettings({"tts/reverb/variant": "fp16"})
    monkeypatch.setattr(tts, "_settings", lambda: settings)
    monkeypatch.setattr(tts, "_reverb_tts", None)
    monkeypatch.setattr(tts, "_reverb_model_key", None)
    monkeypatch.setattr(tts, "_reverb_snapshot", lambda *args: "/tmp/model")
    loads = []
    model = object()
    fake_tts = SimpleNamespace(
        from_pretrained=lambda *args, **kwargs: loads.append((args, kwargs)) or model
    )
    monkeypatch.setitem(sys.modules, "reverb_tts", SimpleNamespace(TTS=fake_tts))
    monkeypatch.setitem(
        sys.modules,
        "reverb_tts.tts",
        SimpleNamespace(CODEC="codec", CODEC_REVISION="v1", REPOSITORY="repo", REVISION="v1"),
    )
    statuses = []

    assert tts._load_reverb(status=statuses.append) is model
    assert tts._load_reverb(status=statuses.append) is model
    assert len(loads) == 1
    assert loads[0][1]["device"] == "cuda"
    assert statuses == ["Reverb: ROCm", "Loading Reverb-TTS model…"]


def test_release_reverb_clears_model_voice_and_cuda_cache(monkeypatch):
    monkeypatch.setattr(tts, "_reverb_tts", object())
    monkeypatch.setattr(tts, "_reverb_model_key", "fp16")
    monkeypatch.setattr(tts, "_reverb_voice", object())
    monkeypatch.setattr(tts, "_reverb_voice_key", ("ref", "words", "en"))
    emptied = []
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            empty_cache=lambda: emptied.append(True),
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    tts.release_reverb()

    assert tts._reverb_tts is None
    assert tts._reverb_model_key is None
    assert tts._reverb_voice is None
    assert tts._reverb_voice_key is None
    assert emptied == [True]
