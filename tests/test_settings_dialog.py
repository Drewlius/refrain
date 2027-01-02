"""DJ voice settings visibility and feedback tests."""

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from refrain.ui import settings_dialog

_app = QApplication.instance() or QApplication([])


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key, default=None, type=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        pass


def make_dialog(monkeypatch, engine="reverb"):
    settings = FakeSettings({"tts/engine": engine})
    monkeypatch.setattr(settings_dialog, "available_piper_voices", lambda: ["en_US-ryan-high"])
    monkeypatch.setattr(settings_dialog, "current_piper_voice", lambda: "en_US-ryan-high")
    dialog = settings_dialog.SettingsDialog(settings)
    dialog.show()
    _app.processEvents()
    return dialog


def close_dialog(dialog):
    dialog.close()
    dialog.deleteLater()
    _app.processEvents()


def test_only_selected_engine_controls_are_visible(monkeypatch):
    dialog = make_dialog(monkeypatch, "reverb")

    assert dialog.piper_voice.isHidden()
    assert dialog.pitch.isHidden()
    assert not dialog.reference.isHidden()
    assert not dialog.transcript.isHidden()
    assert not dialog.variant.isHidden()
    assert not dialog.backend.isHidden()
    dialog.backend.setCurrentIndex(dialog.backend.findData("cpu"))
    dialog._save_voice_settings()
    assert dialog.settings.value("tts/reverb/backend") == "cpu"
    dialog.settings.setValue("tts/reverb/last_device", "ROCm: AMD Radeon " + "Pro " * 40)
    dialog._voice_tested("Ready")
    assert dialog.device.text().startswith("ROCm:")

    dialog.engine.setCurrentIndex(dialog.engine.findData("piper"))
    assert not dialog.piper_voice.isHidden()
    assert not dialog.pitch.isHidden()
    assert dialog.reference.isHidden()
    assert dialog.transcript.isHidden()
    assert dialog.variant.isHidden()
    assert dialog.backend.isHidden() and dialog.device.isHidden()

    dialog.engine.setCurrentIndex(dialog.engine.findData("espeak"))
    assert dialog.piper_voice.isHidden()
    assert dialog.pitch.isHidden()
    assert dialog.reference.isHidden()
    assert dialog.transcript.isHidden()
    assert dialog.variant.isHidden()
    close_dialog(dialog)


def test_auto_shows_both_possible_engine_controls(monkeypatch):
    dialog = make_dialog(monkeypatch, "auto")

    assert not dialog.piper_voice.isHidden()
    assert not dialog.pitch.isHidden()
    assert not dialog.reference.isHidden()
    assert not dialog.transcript.isHidden()
    assert not dialog.variant.isHidden()
    close_dialog(dialog)


def test_voice_test_does_not_use_ambiguous_download_load_message(monkeypatch):
    dialog = make_dialog(monkeypatch, "reverb")
    monkeypatch.setattr(dialog, "_save_voice_settings", lambda: None)
    started = threading.Event()
    release = threading.Event()

    def fake_speak(text, status=None, volume=90):
        started.set()
        release.wait(2)
        return "reverb"

    monkeypatch.setattr("refrain.tts.speak", fake_speak)
    dialog._test_voice()

    assert started.wait(1)
    assert dialog.test_result.text() == "Preparing voice test…"
    release.set()
    for _ in range(100):
        _app.processEvents()
        if dialog.test_button.isEnabled():
            break
        time.sleep(0.01)
    assert dialog.test_button.isEnabled()
    close_dialog(dialog)


def test_background_settings_persist_size_and_opacity(monkeypatch):
    dialog = make_dialog(monkeypatch, "reverb")
    dialog.background_enabled.setChecked(True)
    dialog.background_size.setValue(25)
    dialog.background_opacity.setValue(0)

    dialog._save()

    assert dialog.settings.values["library/background_enabled"] is True
    assert dialog.settings.values["library/background_size"] == 25
    assert dialog.settings.values["library/background_opacity"] == 0
    assert dialog.background_size.minimum() == 25
    assert dialog.background_size.maximum() == 100
    assert dialog.background_opacity.minimum() == 0
    assert dialog.background_opacity.maximum() == 100
    close_dialog(dialog)
