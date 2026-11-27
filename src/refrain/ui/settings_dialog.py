"""Settings dialog: ListenBrainz, DJ voice (Reverb/Piper), scrobbling toggle."""

import threading

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..scrobbler import validate_token


class SettingsDialog(QDialog):
    validated = Signal(bool, str)
    voice_tested = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(440)
        self.settings = settings

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.scrobble_enabled = QCheckBox("Scrobble plays to ListenBrainz")
        self.scrobble_enabled.setChecked(settings.value("listenbrainz/enabled", True, type=bool))
        form.addRow(self.scrobble_enabled)

        self.token = QLineEdit(settings.value("listenbrainz/token", ""))
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("User token from listenbrainz.org/settings")
        form.addRow("ListenBrainz token", self.token)
        layout.addLayout(form)

        self.verify_button = QPushButton("Verify Token")
        self.verify_button.clicked.connect(self._verify)
        self.verify_result = QLabel("")
        self.verify_result.setWordWrap(True)
        layout.addWidget(self.verify_button)
        layout.addWidget(self.verify_result)
        self.validated.connect(self._validated)

        layout.addWidget(self._build_voice_group())

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_voice_group(self):
        settings = self.settings
        group = QGroupBox("DJ Voice (announcements)")
        form = QFormLayout(group)

        self.engine = QComboBox()
        self.engine.addItem("Auto (Reverb if configured, else Piper)", "auto")
        self.engine.addItem("Reverb-TTS voice clone", "reverb")
        self.engine.addItem("Piper (lightweight neural)", "piper")
        self.engine.addItem("espeak-ng (robotic fallback)", "espeak")
        current = settings.value("tts/engine", "auto")
        self.engine.setCurrentIndex(max(0, self.engine.findData(current)))
        form.addRow("Engine", self.engine)

        reference_row = QHBoxLayout()
        self.reference = QLineEdit(settings.value("tts/reverb/reference", ""))
        self.reference.setPlaceholderText("3–10 seconds of speech (wav, mp3, m4a, flac…)")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_reference)
        reference_row.addWidget(self.reference, 1)
        reference_row.addWidget(browse)
        form.addRow("Reference clip", reference_row)

        self.transcript = QPlainTextEdit(settings.value("tts/reverb/transcript", ""))
        self.transcript.setPlaceholderText(
            "Exact transcript of ONLY the words spoken in the clip "
            "(a mismatch produces garbled audio)"
        )
        self.transcript.setMaximumHeight(70)
        form.addRow("Transcript", self.transcript)

        self.variant = QComboBox()
        for label in [
            "int8 (medium, recommended)",
            "fp16 (high, GPU)",
            "fp32 (highest, slow)",
            "int4 (smallest)",
        ]:
            self.variant.addItem(label, label.split(" ")[0])
        self.variant.setCurrentIndex(
            max(0, self.variant.findData(settings.value("tts/reverb/variant", "int8")))
        )
        form.addRow("Model quality", self.variant)

        self.test_button = QPushButton("Test Voice")
        self.test_button.clicked.connect(self._test_voice)
        self.test_result = QLabel("")
        self.test_result.setWordWrap(True)
        form.addRow(self.test_button, self.test_result)
        self.voice_tested.connect(self._voice_tested)
        return group

    def _browse_reference(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose reference audio (3–10 seconds of speech)",
            self.reference.text(),
            "Audio files (*.wav *.mp3 *.m4a *.mp4 *.flac *.ogg *.opus);;All files (*)",
        )
        if path:
            self.reference.setText(path)

    def _test_voice(self):
        # Persist first so the synthesis reads the values on screen.
        self._save_voice_settings()
        self.test_button.setEnabled(False)
        self.test_result.setText("Generating (first run downloads/loads the model)…")

        def work():
            try:
                from ..tts import speak

                engine = speak("This is your Refrain DJ voice. Enjoy the music.")
                self.voice_tested.emit(f"Played with engine: {engine}")
            except Exception as exc:
                self.voice_tested.emit(f"Failed: {exc}")

        threading.Thread(target=work, daemon=True).start()

    def _voice_tested(self, message):
        self.test_button.setEnabled(True)
        self.test_result.setText(message)

    def _save_voice_settings(self):
        self.settings.setValue("tts/engine", self.engine.currentData())
        self.settings.setValue("tts/reverb/reference", self.reference.text().strip())
        self.settings.setValue("tts/reverb/transcript", self.transcript.toPlainText().strip())
        self.settings.setValue("tts/reverb/variant", self.variant.currentData())

    def _verify(self):
        token = self.token.text().strip()
        self.verify_button.setEnabled(False)
        self.verify_result.setText("Checking…")

        def work():
            ok, detail = validate_token(token)
            self.validated.emit(ok, detail)

        threading.Thread(target=work, daemon=True).start()

    def _validated(self, ok, detail):
        self.verify_button.setEnabled(True)
        self.verify_result.setText(f"Valid. User: {detail}" if ok else f"Invalid: {detail}")

    def _save(self):
        self.settings.setValue("listenbrainz/token", self.token.text().strip())
        self.settings.setValue("listenbrainz/enabled", self.scrobble_enabled.isChecked())
        self._save_voice_settings()
        self.accept()
