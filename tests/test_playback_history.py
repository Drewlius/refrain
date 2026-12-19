"""Playback-order history and Recent Plays view tests."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from refrain.library import Library
from refrain.tags import Tags
from refrain.ui import main_window
from refrain.ui.main_window import MainWindow

_app = QApplication.instance() or QApplication([])


class Player:
    def __init__(self):
        self.position = 30.0
        self.duration = 100.0
        self.current_path = None
        self.paused = False
        self.on_event = None
        self.played = []
        self.seeks = []

    def play(self, path):
        self.current_path = path
        self.played.append(path)

    def seek(self, seconds):
        self.position = seconds
        self.seeks.append(seconds)

    def pause(self, paused):
        self.paused = paused

    def toggle_pause(self):
        self.paused = not self.paused

    def stop(self):
        self.current_path = None

    def set_volume(self, value):
        self.volume = value

    def set_equalizer(self, preamp, gains):
        self.equalizer = (preamp, gains)

    def close(self):
        pass


class Mpris:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class Control:
    def __init__(self, parent):
        self.command = SimpleNamespace(connect=lambda slot: None)


@pytest.fixture
def window(monkeypatch, tmp_path):
    _app.settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    monkeypatch.setattr(main_window, "ControlServer", Control)
    library = Library(tmp_path / "library.db")
    for name in ("A", "B", "C"):
        library._upsert(
            f"/music/{name}.mp3",
            Tags(title=name, artist="Artist", album="Album", duration=100.0),
            1.0,
            100,
        )
    player = Player()
    window = MainWindow(_app, library, player, Mpris())
    window._update_track_background = lambda animate: None
    yield window, library, player
    window.scrobbler.close()
    window.tray.hide()
    library.close()
    window.deleteLater()
    _app.processEvents()


def test_previous_and_next_follow_actual_playback_order_during_shuffle(window):
    window, library, player = window
    tracks = library.tracks()
    a, b, c = tracks
    window._shuffle = True
    for track in tracks:
        window.play_track(track, queue=tracks)

    player.position = 0.0
    window.previous_track()
    assert window._current == b
    window.previous_track()
    assert window._current == a
    window.next_track()
    assert window._current == b
    window.next_track()
    assert window._current == c
    assert player.seeks == []


def test_previous_without_history_leaves_current_track_alone(window):
    window, library, player = window
    track = library.tracks()[0]
    window.play_track(track, queue=library.tracks())
    player.position = 0.0

    window.previous_track()

    assert window._current == track
    assert player.seeks == []


def test_previous_rewinds_current_track_when_past_threshold(window):
    window, library, player = window
    track = library.tracks()[0]
    window.play_track(track, queue=library.tracks())
    player.position = 30.0

    window.previous_track()

    assert window._current == track
    assert player.seeks == [0]


def test_recent_plays_view_lists_and_plays_persistent_history(window):
    window, library, player = window
    a, b, _c = library.tracks()
    library.record_play(a.id, played_at=1000)
    library.record_play(b.id, played_at=2000)
    library.record_play(a.id, played_at=3000)

    window.show_view("recent")

    assert list(window._nav_buttons) == ["tracks", "albums", "artists", "recent"]
    assert window.views.currentWidget() is window.recent_list
    assert window.recent_list.count() == 3
    assert [window.recent_list.item(i).data(Qt.UserRole).title for i in range(3)] == ["A", "B", "A"]

    window._recent_activated(window.recent_list.item(1))
    assert window._current.id == b.id
    assert player.played[-1] == b.path
    assert window._queue == window._recent_tracks


def test_recent_plays_empty_state_does_not_start_playback(window):
    window, _library, player = window

    window.show_view("recent")

    assert window.recent_list.count() == 1
    assert window.recent_list.item(0).text() == "No recent plays yet."
    window._recent_activated(window.recent_list.item(0))
    assert player.played == []
