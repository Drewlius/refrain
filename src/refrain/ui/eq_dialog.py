"""Equaliser dialog: 10 bands + preamp, presets, live apply."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from ..eq import BAND_LABELS, MAX_GAIN_DB, MIN_GAIN_DB, PRESETS


class EqualizerDialog(QDialog):
    # (enabled, preamp_db, gains)
    changed = Signal(bool, float, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Equalizer")
        self.setMinimumWidth(560)
        self._updating = False

        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.enable = QCheckBox("Enable equalizer")
        self.enable.setChecked(True)
        self.preset = QComboBox()
        self.preset.addItems(list(PRESETS) + ["Custom"])
        self.preset.currentTextChanged.connect(self._preset_selected)
        reset = QPushButton("Reset")
        reset.clicked.connect(self._reset)
        top.addWidget(self.enable)
        top.addStretch(1)
        top.addWidget(QLabel("Preset:"))
        top.addWidget(self.preset)
        top.addWidget(reset)
        layout.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        self._bands = []
        self._band_values = []
        for i, label in enumerate(BAND_LABELS):
            slider = QSlider(Qt.Vertical)
            slider.setRange(int(MIN_GAIN_DB * 10), int(MAX_GAIN_DB * 10))
            slider.setValue(0)
            slider.setMinimumHeight(180)
            slider.valueChanged.connect(self._sliders_changed)
            value = QLabel("0.0")
            value.setAlignment(Qt.AlignCenter)
            name = QLabel(label)
            name.setAlignment(Qt.AlignCenter)
            grid.addWidget(value, 0, i)
            grid.addWidget(slider, 1, i, alignment=Qt.AlignCenter)
            grid.addWidget(name, 2, i)
            self._bands.append(slider)
            self._band_values.append(value)
        layout.addLayout(grid)

        preamp_row = QHBoxLayout()
        preamp_row.addWidget(QLabel("Preamp:"))
        self.preamp = QSlider(Qt.Horizontal)
        self.preamp.setRange(-240, 120)  # -24.0 .. +12.0 dB
        self.preamp.setValue(0)
        self.preamp.valueChanged.connect(self._sliders_changed)
        self.preamp_value = QLabel("0.0 dB")
        self.preamp_value.setMinimumWidth(64)
        preamp_row.addWidget(self.preamp, 1)
        preamp_row.addWidget(self.preamp_value)
        layout.addLayout(preamp_row)

        self.enable.toggled.connect(self._sliders_changed)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)

    # ------------------------------------------------------------------ state

    def gains(self):
        return [s.value() / 10.0 for s in self._bands]

    def set_state(self, enabled, preamp_db, gains):
        self._updating = True
        try:
            self.enable.setChecked(enabled)
            self.preamp.setValue(round(preamp_db * 10))
            for slider, gain in zip(self._bands, gains, strict=True):
                slider.setValue(round(gain * 10))
            self._refresh_labels()
        finally:
            self._updating = False

    # ------------------------------------------------------------------ slots

    def _refresh_labels(self):
        for slider, label in zip(self._bands, self._band_values, strict=True):
            label.setText(f"{slider.value() / 10.0:+.1f}")
        self.preamp_value.setText(f"{self.preamp.value() / 10.0:+.1f} dB")

    def _sliders_changed(self):
        if self._updating:
            return
        self._refresh_labels()
        sender = self.sender()
        if sender in self._bands and self.preset.currentText() != "Custom":
            self._updating = True
            self.preset.setCurrentText("Custom")
            self._updating = False
        self.changed.emit(self.enable.isChecked(), self.preamp.value() / 10.0, self.gains())

    def _preset_selected(self, name):
        if self._updating or name not in PRESETS:
            return
        self._updating = True
        for slider, gain in zip(self._bands, PRESETS[name], strict=True):
            slider.setValue(round(gain * 10))
        self._updating = False
        self._sliders_changed()

    def _reset(self):
        self._updating = True
        self.preset.setCurrentText("Flat")
        self.preamp.setValue(0)
        for slider in self._bands:
            slider.setValue(0)
        self._updating = False
        self._sliders_changed()
