"""Track table with an optional, configurable album-art backdrop."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QTableView


class TrackTableView(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._background_source = QImage()
        self._background_scaled = QImage()
        self.background_enabled = False
        self.background_size = 100
        self.background_opacity = 30

    def configure_background(self, enabled, size, opacity):
        self.background_enabled = enabled
        self.background_size = max(25, min(100, int(size)))
        self.background_opacity = max(0, min(100, int(opacity)))
        self._update_background_geometry()
        self.viewport().update()

    def set_background_source(self, image):
        self._background_source = QImage(image)
        self._update_background_geometry()
        self.viewport().update()

    def _update_background_geometry(self):
        if self._background_source.isNull():
            self._background_scaled = QImage()
            return
        viewport = self.viewport().size()
        width = viewport.width() * self.background_size // 100
        height = viewport.height() * self.background_size // 100
        if width < 1 or height < 1:
            self._background_scaled = QImage()
            return
        scaled = self._background_source.scaled(
            width,
            height,
            Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        x = max(0, (scaled.width() - width) // 2)
        y = max(0, (scaled.height() - height) // 2)
        self._background_scaled = scaled.copy(x, y, width, height)

    def background_rectangle(self):
        rectangle = self._background_scaled.rect()
        rectangle.moveCenter(self.viewport().rect().center())
        return rectangle

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_background_geometry()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.background_enabled or self._background_scaled.isNull():
            return
        if self.background_opacity == 0:
            return
        painter = QPainter(self.viewport())
        painter.setOpacity(self.background_opacity / 100)
        rectangle = self._background_scaled.rect()
        rectangle.moveCenter(self.viewport().rect().center())
        painter.drawImage(rectangle, self._background_scaled)
        painter.end()
