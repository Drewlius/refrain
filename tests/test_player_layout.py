"""Playback bar layout regression tests."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from refrain.ui.main_window import MainWindow

_app = QApplication.instance() or QApplication([])


def test_transport_controls_do_not_move_for_long_track_labels():
    window = QWidget()
    window._seek_released = lambda: None
    window._shuffle_toggled = lambda checked: None
    window.previous_track = lambda: None
    window.play_pause = lambda: None
    window.next_track = lambda: None
    window._cycle_repeat = lambda: None
    window._show_quick_add_playlist = lambda: None
    window._toggle_favorite = lambda: None
    window._volume_changed = lambda value: None
    window.setLayout(MainWindow._build_player_bar(window))
    window.resize(1100, 110)
    window.track_totals.setText("6141 tracks · 20961:50")
    window.show()
    _app.processEvents()
    assert window.track_totals.x() == window.title_label.x()
    assert window.track_totals.y() > window.title_label.geometry().bottom()
    buttons = (
        window.quick_add_button,
        window.shuffle_button,
        window.prev_button,
        window.play_button,
        window.next_button,
        window.repeat_button,
        window.favorite_button,
    )
    positions = {button: button.pos() for button in buttons}
    assert window.quick_add_button.geometry().right() < window.shuffle_button.geometry().left()
    assert window.favorite_button.geometry().left() > window.repeat_button.geometry().right()
    from PySide6.QtCore import Qt

    window.playlist_feedback.setText("Added 1 to Playlist.")
    window.playlist_feedback.show()
    _app.processEvents()
    assert window.playlist_feedback.alignment() & Qt.AlignHCenter
    assert window.playlist_feedback.geometry().left() > window.favorite_button.geometry().right()
    assert window.playlist_feedback.geometry().right() < window.volume.geometry().left()

    window.title_label.setText("An extremely long track title " * 30)
    window.artist_label.setText("An extremely long artist and album label " * 20)
    _app.processEvents()
    assert window.track_totals.y() > window.artist_label.geometry().bottom()
    assert window.track_totals.geometry().right() < window.quick_add_button.x()

    for button, position in positions.items():
        assert button.pos() == position
    window.close()
    window.deleteLater()
    _app.processEvents()
