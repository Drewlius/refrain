"""All Music artwork background tests."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from refrain.ui.track_table import TrackTableView

_app = QApplication.instance() or QApplication([])


def test_background_size_opacity_and_centering():
    table = TrackTableView()
    table.resize(400, 200)
    source = QImage(100, 50, QImage.Format_RGB32)
    source.fill(0xFF0000FF)
    table.set_background_source(source)
    table.configure_background(True, 50, 40)
    table.show()
    _app.processEvents()

    assert table.background_enabled
    assert table.background_size == 50
    assert table.background_opacity == 40
    assert table._background_scaled.width() == table.viewport().width() // 2
    assert table._background_scaled.height() == table.viewport().height() // 2
    assert table.background_rectangle().center() == table.viewport().rect().center()
    assert not table.grab().isNull()

    table.configure_background(True, 25, 0)
    assert table.background_size == 25
    assert table.background_opacity == 0
    table.configure_background(False, 100, 30)
    assert not table.background_enabled
    table.close()
    table.deleteLater()
    _app.processEvents()
