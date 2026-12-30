"""Library column layout and track table artwork."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QHeaderView, QTableView

from ..theme import scaled


class LibraryHeader(QHeaderView):
    def __init__(self, widths, fill_columns, parent):
        super().__init__(Qt.Horizontal, parent)
        self._widths = widths
        self._fill_columns = fill_columns
        self._zoom = 100
        self._auto_fit = True
        self.setSectionsMovable(True)
        self.setFirstSectionMovable(True)
        self.setSectionResizeMode(QHeaderView.Interactive)
        self.setStretchLastSection(False)
        self.setMinimumSectionSize(40)

        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit_columns)
        self.geometriesChanged.connect(self._fit_timer.start)
        self.sectionResized.connect(lambda *_: self._fit_timer.start())

    def set_zoom(self, zoom):
        if zoom == self._zoom:
            return
        previous, self._zoom = self._zoom, zoom
        if self._auto_fit:
            self.setMinimumSectionSize(scaled(40, zoom))
            self._fit_timer.start()
            return

        hidden = [column for column in range(self.count()) if self.isSectionHidden(column)]
        for column in hidden:
            self.showSection(column)
        widths = [self.sectionSize(column) for column in range(self.count())]
        self.setMinimumSectionSize(scaled(40, zoom))
        for column, width in enumerate(widths):
            self.resizeSection(column, round(width * zoom / previous))
        for column in hidden:
            self.hideSection(column)

    def _fit_columns(self):
        if not self._auto_fit:
            return
        widths = {
            column: scaled(width, self._zoom)
            for column, width in enumerate(self._widths)
            if column < self.count() and not self.isSectionHidden(column)
        }
        if not widths:
            return
        fill = [column for column in self._fill_columns if column in widths] or list(widths)
        share, remainder = divmod(max(0, self.viewport().width() - sum(widths.values())), len(fill))
        for index, column in enumerate(fill):
            widths[column] += share + int(index < remainder)
        for column, width in widths.items():
            self.resizeSection(column, width)

    def mouseMoveEvent(self, event):
        before = self.length()
        super().mouseMoveEvent(event)
        if before != self.length():
            self._auto_fit = False

    def mouseDoubleClickEvent(self, event):
        before = self.length()
        super().mouseDoubleClickEvent(event)
        if before != self.length():
            self._auto_fit = False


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
