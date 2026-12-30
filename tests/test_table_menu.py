"""Track table context menu regression tests."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QTableView, QWidget

from refrain.library import Track
from refrain.ui.main_window import COLUMNS, MainWindow, TracksModel

_app = QApplication.instance() or QApplication([])


def make_window(tracks=None):
    window = QWidget()
    window.table = QTableView(window)
    window.model = TracksModel(window)
    window.model.set_tracks(tracks or [])
    window.table.setModel(window.model)
    window._view_playlist = None
    window._add_column_actions = lambda menu: MainWindow._add_column_actions(window, menu)
    window._add_playlist_actions = lambda menu, track_ids: MainWindow._add_playlist_actions(
        window, menu, track_ids
    )
    window._populate_playlist_menu = lambda menu, track_ids: MainWindow._populate_playlist_menu(
        window, menu, track_ids
    )
    return window


def test_all_columns_can_be_restored_from_table_background():
    window = make_window()
    for column in range(len(COLUMNS)):
        window.table.setColumnHidden(column, True)

    menu = MainWindow._build_table_menu(window, QPoint())

    columns_action = menu.actions()[0]
    assert columns_action.text() == "Columns"
    column_actions = columns_action.menu().actions()
    assert len(column_actions) == len(COLUMNS)
    assert all(not action.isChecked() for action in column_actions)

    column_actions[0].trigger()
    assert not window.table.isColumnHidden(0)
    window.close()
    window.deleteLater()
    _app.processEvents()


def test_track_menu_has_path_actions():
    track = Track(id=1, path="/music/song.mp3", title="Song")
    window = make_window([track])
    window.table.indexAt = lambda pos: window.model.index(0, 0)
    window.play_track = lambda *args, **kwargs: None
    window.edit_tags = lambda track: None
    window._show_in_file_manager = lambda track: None
    window._copy_track_path = lambda track: None
    window._add_to_playlist = lambda *args: None
    window._add_to_new_playlist = lambda track: None
    window._remove_from_library = lambda track: None
    window.library = SimpleNamespace(playlists=lambda **kwargs: [])

    menu = MainWindow._build_table_menu(window, QPoint())

    labels = [action.text() for action in menu.actions()]
    assert "Show in File Manager" in labels
    assert "Copy Path" in labels
    window.close()
    window.deleteLater()
    _app.processEvents()
