"""Piper voice selection and settings tests."""

import sys
from pathlib import Path
from types import SimpleNamespace

from refrain import tts


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key, default=None):
        return self.values.get(key, default)


def install_voice(directory, name):
    (directory / f"{name}.onnx").touch()
    (directory / f"{name}.onnx.json").touch()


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
