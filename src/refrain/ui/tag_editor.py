"""Basic tag editor dialog."""

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from ..tags import Tags


class TagEditorDialog(QDialog):
    def __init__(self, track, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit Tags — {track.title}")
        self.setMinimumWidth(420)
        self.track = track

        layout = QVBoxLayout(self)
        path_label = QLabel(track.path)
        path_label.setWordWrap(True)
        path_label.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(path_label)

        form = QFormLayout()
        self.fields = {}
        labels = {
            "title": "Title",
            "artist": "Artist",
            "album": "Album",
            "album_artist": "Album artist",
            "genre": "Genre",
            "year": "Year",
            "track": "Track (e.g. 3/12)",
        }
        for key in Tags.EDITABLE_FIELDS:
            label = labels.get(key, key.replace("_", " ").title())
            edit = QLineEdit(getattr(track, key))
            form.addRow(label, edit)
            self.fields[key] = edit
        layout.addLayout(form)

        note = QLabel(
            "Tags are written atomically — the original file is only replaced "
            "after the edit has been verified."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def tags(self):
        values = {key: edit.text().strip() for key, edit in self.fields.items()}
        return Tags(duration=self.track.duration, **values)
