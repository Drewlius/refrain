"""Application and tray icon tests."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from refrain.app import _make_icon

_app = QApplication.instance() or QApplication([])


def test_packaged_icon_loads_for_application_and_tray():
    icon = _make_icon()
    assert not icon.isNull()
    assert not icon.pixmap(64, 64).isNull()
    assert Path("src/refrain/refrain.svg").is_file()
    assert "Icon=refrain" in Path("data/refrain.desktop").read_text().splitlines()
