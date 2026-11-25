"""Cover-art loading with an in-memory cache and generated fallback tiles."""

import hashlib

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QIcon, QPainter, QPixmap

from ..tags import read_cover

_CACHE = {}


def _fallback(text, size):
    key = hashlib.md5(text.encode()).digest()
    pixmap = QPixmap(size, size)
    hue = int(key[0] / 255 * 359)
    c1 = QColor.fromHsl(hue, 140, 90)
    c2 = QColor.fromHsl((hue + 60) % 360, 150, 55)
    gradient = QConicalGradient(size / 2, size / 2, 0)
    gradient.setColorAt(0, c1)
    gradient.setColorAt(1, c2)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.fillRect(0, 0, size, size, QBrush(gradient))
    painter.setPen(QColor(255, 255, 255, 220))
    font = QFont()
    font.setPixelSize(int(size * 0.42))
    font.setBold(True)
    painter.setFont(font)
    initial = (text.strip()[:1] or "♪").upper()
    painter.drawText(pixmap.rect(), Qt.AlignCenter, initial)
    painter.end()
    return pixmap


def cover_pixmap(path, text, size):
    """Cover for the file at *path*, scaled to *size*. Falls back to a tile
    generated from the album/artist name. Results are cached."""
    key = (path, size)
    if key in _CACHE:
        return _CACHE[key]
    pixmap = QPixmap()
    data = read_cover(path)
    if data:
        pixmap.loadFromData(data)
    if pixmap.isNull():
        pixmap = _fallback(text, size)
    else:
        pixmap = pixmap.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        if pixmap.width() != size or pixmap.height() != size:
            # Center-crop to a square.
            x = max(0, (pixmap.width() - size) // 2)
            y = max(0, (pixmap.height() - size) // 2)
            pixmap = pixmap.copy(x, y, size, size)
    _CACHE[key] = pixmap
    return pixmap


def cover_icon(path, text, size):
    return QIcon(cover_pixmap(path, text, size))
