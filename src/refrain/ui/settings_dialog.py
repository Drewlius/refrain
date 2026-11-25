"""Settings dialog: ListenBrainz token and scrobbling toggle."""

import threading

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..scrobbler import validate_token


class SettingsDialog(QDialog):
    validated = Signal(bool, str)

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

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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
        self.accept()
