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
    window._volume_changed = lambda value: None
    window.setLayout(MainWindow._build_player_bar(window))
    window.show()
    _app.processEvents()
    buttons = (
        window.shuffle_button,
        window.prev_button,
        window.play_button,
        window.next_button,
        window.repeat_button,
    )
    positions = {button: button.pos() for button in buttons}

    window.title_label.setText("An extremely long track title " * 30)
    window.artist_label.setText("An extremely long artist and album label " * 20)
    _app.processEvents()

    for button, position in positions.items():
        assert button.pos() == position
    window.close()
    window.deleteLater()
    _app.processEvents()
