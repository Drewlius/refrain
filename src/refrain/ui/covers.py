"""Persistent cover-art cache with thread-safe QImage loading."""

import hashlib
import os
import threading
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QIcon, QImage, QPainter, QPixmap

from ..tags import read_cover

_CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "refrain" / "covers"
_SOURCE_CACHE = {}
_SCALED_CACHE = {}
_cache_lock = threading.RLock()


def _signature(path):
    try:
        stat = Path(path).stat()
    except OSError:
        return str(path), 0, 0
    return str(path), stat.st_mtime_ns, stat.st_size


def _remember(cache, key, image, limit):
    cache[key] = image
    if len(cache) > limit:
        cache.pop(next(iter(cache)))


def _cache_file(path):
    digest = hashlib.sha256(repr(_signature(path)).encode()).hexdigest()
    return _CACHE_DIR / f"{digest}.cover"


def read_cover_cached(path):
    """Read original art bytes from the persistent cache when possible."""
    cache_file = _cache_file(path)
    with _cache_lock:
        try:
            if cache_file.is_file():
                return cache_file.read_bytes() or None
            data = read_cover(path)
        except Exception:
            data = None
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache_file.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_bytes(data or b"")
            os.replace(temporary, cache_file)
        except OSError:
            pass
        return data


def _fallback(text, size):
    key = hashlib.md5(text.encode()).digest()
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    hue = int(key[0] / 255 * 359)
    c1 = QColor.fromHsl(hue, 140, 90)
    c2 = QColor.fromHsl((hue + 60) % 360, 150, 55)
    gradient = QConicalGradient(size / 2, size / 2, 0)
    gradient.setColorAt(0, c1)
    gradient.setColorAt(1, c2)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.fillRect(0, 0, size, size, QBrush(gradient))
    painter.setPen(QColor(255, 255, 255, 220))
    font = QFont()
    font.setPixelSize(int(size * 0.42))
    font.setBold(True)
    painter.setFont(font)
    initial = (text.strip()[:1] or "♪").upper()
    painter.drawText(image.rect(), Qt.AlignCenter, initial)
    painter.end()
    return image


def fallback_icon(text, size):
    return QIcon(QPixmap.fromImage(_fallback(text, size)))


def cover_source(path, text=""):
    """Return the original cover image without resizing it."""
    key = _signature(path)
    with _cache_lock:
        if key in _SOURCE_CACHE:
            return _SOURCE_CACHE[key]
        data = read_cover_cached(path)
        image = QImage()
        if data:
            image.loadFromData(data)
        if image.isNull():
            image = _fallback(text, 512)
        _remember(_SOURCE_CACHE, key, image, 64)
        return image


def cover_image(path, text, size):
    """Return a square cover, loaded without audio reads on warm starts."""
    key = (*_signature(path), size)
    with _cache_lock:
        if key in _SCALED_CACHE:
            return _SCALED_CACHE[key]
        image = cover_source(path, text)
        if image.width() != size or image.height() != size:
            image = image.scaled(
                size,
                size,
                Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation,
            )
            x = max(0, (image.width() - size) // 2)
            y = max(0, (image.height() - size) // 2)
            image = image.copy(x, y, size, size)
        _remember(_SCALED_CACHE, key, image, 512)
        return image


def cover_pixmap(path, text, size):
    return QPixmap.fromImage(cover_image(path, text, size))


def cover_icon(path, text, size):
    return QIcon(cover_pixmap(path, text, size))
