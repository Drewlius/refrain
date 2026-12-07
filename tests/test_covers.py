"""Persistent cover cache tests."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from refrain.ui import covers

_app = QApplication.instance() or QApplication([])


def png_bytes():
    image = QImage(8, 8, QImage.Format_RGB32)
    image.fill(0xFFFF0000)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def test_cover_reads_survive_memory_cache_clear(monkeypatch, tmp_path):
    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"audio")
    monkeypatch.setattr(covers, "_CACHE_DIR", tmp_path / "covers")
    covers._SOURCE_CACHE.clear()
    covers._SCALED_CACHE.clear()
    calls = []
    monkeypatch.setattr(covers, "read_cover", lambda path: calls.append(path) or png_bytes())

    first = covers.cover_image(audio, "Album", 32)
    covers._SOURCE_CACHE.clear()
    covers._SCALED_CACHE.clear()
    second = covers.cover_image(audio, "Album", 32)

    assert calls == [audio]
    assert first.size() == second.size()
    assert len(list((tmp_path / "covers").glob("*.cover"))) == 1


def test_missing_cover_is_negatively_cached(monkeypatch, tmp_path):
    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"audio")
    monkeypatch.setattr(covers, "_CACHE_DIR", tmp_path / "covers")
    calls = []
    monkeypatch.setattr(covers, "read_cover", lambda path: calls.append(path) or None)

    assert covers.read_cover_cached(audio) is None
    assert covers.read_cover_cached(audio) is None
    assert calls == [audio]
