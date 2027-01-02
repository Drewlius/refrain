"""Settings dialog: ListenBrainz, DJ voice (Reverb/Piper), scrobbling toggle."""

import sys
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..dj import DJ_SETTINGS, dj_preferences
from ..scrobbler import validate_token
from ..theme import THEMES, ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, display_zoom, scaled
from ..tts import available_piper_voices, current_piper_voice, pitch_semitones


class ZoomControl(QWidget):
    changed = Signal(int)

    def __init__(self, value, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(ZOOM_MIN, ZOOM_MAX)
        self.slider.setSingleStep(ZOOM_STEP)
        self.slider.setPageStep(ZOOM_STEP * 2)
        self.slider.setAccessibleName("Display zoom")
        self.label = QLabel()
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.label)
        self.slider.valueChanged.connect(self._changed)
        self.set_value(value)
        self._changed(value)

    def set_value(self, value):
        self.slider.setValue(value)

    def _changed(self, value):
        self.label.setText(f"{value}%")
        self.changed.emit(value)


class SettingsDialog(QDialog):
    zoom_changed = Signal(int)
    validated = Signal(bool, str)
    voice_status = Signal(str)
    voice_tested = Signal(str)

    def __init__(self, settings, parent=None, *, library_actions=()):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings
        self._original_zoom = display_zoom(settings)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        dj = self._add_tab("DJ Voice", QVBoxLayout())
        dj.addWidget(self._build_dj_group())
        dj.addWidget(self._build_voice_group())
        dj.addStretch()
        self.display_tab = self.tabs.count()
        display = self._add_tab("Display", QVBoxLayout())
        form = QFormLayout()
        self.theme = QComboBox()
        self.theme.addItems(THEMES)
        self.theme.setCurrentText(settings.value("theme", "System"))
        form.addRow("Theme", self.theme)
        self.zoom = ZoomControl(self._original_zoom)
        self.zoom.changed.connect(self._preview_zoom)
        form.addRow("Display zoom", self.zoom)
        display.addLayout(form)
        display.addWidget(self._build_background_group())
        display.addStretch()

        library = self._add_tab("Library", QVBoxLayout())
        for label, action in library_actions:
            button = QPushButton(label)
            button.clicked.connect(action)
            library.addWidget(button)
        library.addStretch()

        self._build_scrobbling_tab()
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(scaled(610, self._original_zoom), scaled(530, self._original_zoom))
        self._fit_dj_tab()

    def _fit_dj_tab(self):
        scroll = self.tabs.widget(0)
        page = scroll.widget() if scroll is not None else None
        if page is None:
            return
        page_height = page.sizeHint().height()
        chrome = scaled(120, self._original_zoom)
        available = self.screen().availableGeometry().height() if self.screen() else 0
        height = page_height + chrome
        if available:
            height = min(height, int(available * 0.92))
        self.resize(max(self.width(), scaled(610, self._original_zoom)), max(self.height(), height))

    def _add_tab(self, title, layout):
        page = QWidget()
        page.setLayout(layout)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        return layout

    def _preview_zoom(self, value):
        self.transcript.setMaximumHeight(scaled(70, value))
        self.zoom_changed.emit(value)

    def reject(self):
        self.zoom_changed.emit(self._original_zoom)
        super().reject()

    def _build_scrobbling_tab(self):
        settings = self.settings
        layout = self._add_tab("Scrobbling", QVBoxLayout())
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

        layout.addWidget(QLabel("More services coming soon: Last.fm and Libre.fm."))
        layout.addStretch()

    def _build_background_group(self):
        group = QGroupBox("All Tracks Background")
        group.setAlignment(Qt.AlignmentFlag.AlignCenter)
        form = QFormLayout(group)
        self.background_enabled = QCheckBox("Show current album art behind tracks")
        self.background_enabled.setChecked(
            self.settings.value("library/background_enabled", False, type=bool)
        )
        form.addRow(self.background_enabled)

        self.background_size = QSpinBox()
        self.background_size.setRange(25, 100)
        self.background_size.setSuffix("%")
        self.background_size.setValue(self.settings.value("library/background_size", 100, type=int))
        form.addRow("Artwork size", self.background_size)

        self.background_opacity = QSpinBox()
        self.background_opacity.setRange(0, 100)
        self.background_opacity.setSuffix("%")
        self.background_opacity.setValue(
            self.settings.value("library/background_opacity", 30, type=int)
        )
        form.addRow("Artwork opacity", self.background_opacity)

        for widget in (self.background_size, self.background_opacity):
            widget.setEnabled(self.background_enabled.isChecked())
        self.background_enabled.toggled.connect(self.background_size.setEnabled)
        self.background_enabled.toggled.connect(self.background_opacity.setEnabled)
        return group

    def _build_dj_group(self):
        group = QGroupBox("DJ Session")
        form = QFormLayout(group)
        preferences = dj_preferences(self.settings)
        self.dj_fields = {}
        for key, label, _, low, high in DJ_SETTINGS:
            field = QSpinBox()
            field.setRange(low, high)
            field.setValue(preferences[key])
            if key.endswith("_volume"):
                field.setSuffix("%")
            self.dj_fields[key] = field
            form.addRow(label, field)
        return group

    def _build_voice_group(self):
        settings = self.settings
        group = QGroupBox("DJ Voice (announcements)")
        group.setAlignment(Qt.AlignmentFlag.AlignCenter)
        form = QFormLayout(group)
        self.voice_form = form

        self.engine = QComboBox()
        self.engine.addItem("Auto (Reverb if configured, else Piper)", "auto")
        self.engine.addItem("Reverb-TTS voice clone", "reverb")
        self.engine.addItem("Piper (lightweight neural)", "piper")
        self.engine.addItem("espeak-ng (robotic fallback)", "espeak")
        current = settings.value("tts/engine", "auto")
        self.engine.setCurrentIndex(max(0, self.engine.findData(current)))
        self.engine.currentIndexChanged.connect(self._update_reverb_fields)
        form.addRow("Engine", self.engine)

        self._piper_voices = available_piper_voices()
        self.piper_voice = QComboBox()
        self.piper_voice.addItems(self._piper_voices or ["No Piper voices installed"])
        current_voice = settings.value("tts/piper/voice", "") or current_piper_voice()
        self.piper_voice.setCurrentIndex(max(0, self.piper_voice.findText(current_voice)))
        form.addRow("Piper voice", self.piper_voice)

        self.pitch = QDoubleSpinBox()
        self.pitch.setRange(-12.0, 12.0)
        self.pitch.setDecimals(1)
        self.pitch.setSingleStep(1.0)
        self.pitch.setSuffix(" semitones")
        configured_pitch = settings.value("tts/piper/pitch", None)
        self.pitch.setValue(
            float(configured_pitch) if configured_pitch is not None else pitch_semitones()
        )
        form.addRow("Piper pitch", self.pitch)

        self.reference_row = QHBoxLayout()
        self.reference = QLineEdit(settings.value("tts/reverb/reference", ""))
        self.reference.setPlaceholderText(
            "WAV, 3-10 seconds (other formats converted automatically)"
        )
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._browse_reference)
        self.reference_row.addWidget(self.reference, 1)
        self.reference_row.addWidget(self.browse_button)
        form.addRow("Reference clip", self.reference_row)

        self.transcript = QPlainTextEdit(settings.value("tts/reverb/transcript", ""))
        self.transcript.setPlaceholderText("Exact Transcript of audio.")
        self.transcript.setMaximumHeight(scaled(70, self._original_zoom))
        form.addRow("Transcript", self.transcript)

        self.variant = QComboBox()
        for label, value in [
            ("int4 - Fast", "int4"),
            ("int8 - Normal", "int8"),
            ("fp16 - Slow", "fp16"),
            ("fp32 - Slowest", "fp32"),
        ]:
            self.variant.addItem(label, value)
        self.variant.setCurrentIndex(
            max(0, self.variant.findData(settings.value("tts/reverb/variant", "int8")))
        )
        form.addRow("Model quality", self.variant)
        self.backend = QComboBox()
        self.backend.addItem("Auto (CUDA, ROCm or CPU)", "auto")
        if getattr(sys, "frozen", False):
            self.backend.addItem("AMD ROCm 7.2", "rocm7.2")
        self.backend.addItem("CPU", "cpu")
        self.backend.setCurrentIndex(
            max(0, self.backend.findData(settings.value("tts/reverb/backend", "auto")))
        )
        form.addRow("Reverb acceleration", self.backend)
        self.device = QLabel()
        self.device.setWordWrap(True)
        self.device.setTextFormat(Qt.TextFormat.PlainText)
        self._refresh_device()
        form.addRow("Last Reverb check", self.device)

        self.pronunciations = QLineEdit(settings.value("tts/pronunciations", ""))
        self.pronunciations.setPlaceholderText(
            "Format: Written=Spoken, separated by commas. Example: WRLD=World, 2Pac=Two Pack"
        )
        form.addRow("Pronunciations", self.pronunciations)

        self.test_button = QPushButton("Test Voice")
        self.test_button.clicked.connect(self._test_voice)
        self.test_result = QLabel("")
        self.test_result.setWordWrap(True)
        form.addRow(self.test_button, self.test_result)
        self.voice_status.connect(self.test_result.setText)
        self.voice_tested.connect(self._voice_tested)
        self._update_reverb_fields()
        return group

    def _update_reverb_fields(self):
        engine = self.engine.currentData()
        reverb_visible = engine in ("auto", "reverb")
        piper_visible = engine in ("auto", "piper")
        for field in (self.reference_row, self.transcript, self.variant, self.backend, self.device):
            self.voice_form.setRowVisible(field, reverb_visible)
        for field in (self.piper_voice, self.pitch):
            self.voice_form.setRowVisible(field, piper_visible)
        self.piper_voice.setEnabled(piper_visible and bool(self._piper_voices))
        self.pitch.setEnabled(piper_visible)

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
        self.test_result.setText("Preparing voice test…")

        volume = self.dj_fields["voice_volume"].value()

        def work():
            try:
                from ..tts import release_reverb, speak

                try:
                    engine = speak(
                        "This is your Refrain DJ voice. Enjoy the music.",
                        status=self.voice_status.emit,
                        volume=volume,
                    )
                finally:
                    release_reverb()
                self.voice_tested.emit(f"Playing with engine: {engine}")
            except Exception as exc:
                self.voice_tested.emit(f"Failed: {exc}")

        threading.Thread(target=work, daemon=True).start()

    def _voice_tested(self, message):
        self.settings.sync()
        self._refresh_device()
        self.test_button.setEnabled(True)
        self.test_result.setText(message)

    def _refresh_device(self):
        self.device.setText(
            self.settings.value("tts/reverb/last_device", "Run Test Voice to check")
        )

    def _save_voice_settings(self):
        self.settings.setValue("tts/engine", self.engine.currentData())
        if self._piper_voices:
            self.settings.setValue("tts/piper/voice", self.piper_voice.currentText())
        self.settings.setValue("tts/piper/pitch", self.pitch.value())
        self.settings.setValue("tts/reverb/reference", self.reference.text().strip())
        self.settings.setValue("tts/reverb/transcript", self.transcript.toPlainText().strip())
        self.settings.setValue("tts/reverb/variant", self.variant.currentData())
        self.settings.setValue("tts/reverb/backend", self.backend.currentData())
        self.settings.setValue("tts/pronunciations", self.pronunciations.text().strip())
        self.settings.sync()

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
        self.settings.setValue("theme", self.theme.currentText())
        self.settings.setValue("display/zoom", self.zoom.slider.value())
        self.settings.setValue("listenbrainz/token", self.token.text().strip())
        self.settings.setValue("listenbrainz/enabled", self.scrobble_enabled.isChecked())
        self.settings.setValue("library/background_enabled", self.background_enabled.isChecked())
        self.settings.setValue("library/background_size", self.background_size.value())
        self.settings.setValue("library/background_opacity", self.background_opacity.value())
        for key, field in self.dj_fields.items():
            self.settings.setValue(f"dj/{key}", field.value())
        self._save_voice_settings()
        self.accept()
