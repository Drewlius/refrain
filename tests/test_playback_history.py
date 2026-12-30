"""Playback-order history and Recent Plays view tests."""

import json
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog

from refrain import control, mcp_server
from refrain.library import Library
from refrain.mpris import MprisService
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
        self.handler = None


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

    player.position = 0
    window.previous_track()
    assert window._current == b
    window.previous_track()
    assert window._current == a
    window.next_track()
    assert window._current == b
    window.next_track()
    assert window._current == c
    assert player.seeks == []


def test_previous_restarts_current_track_without_history(window):
    window, library, player = window
    track = library.tracks()[0]
    window.play_track(track, queue=library.tracks())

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


def test_playlist_control_reports_deferred_start_with_modal_dialog(window, monkeypatch):
    window, library, player = window
    name = f"refrain-test-modal-{os.getpid()}"
    monkeypatch.setattr(control, "SOCKET_NAME", name)
    monkeypatch.setattr(control, "SOCKET_ADDRESS", f"\0{name}")
    server = control.ControlServer(window)
    dialog = QDialog(window)
    track = library.tracks()[0]
    empty_id = library.create_playlist("Empty")
    playlist_id = library.create_playlist("Starts with an intro")
    library.add_to_playlist(playlist_id, [track.id])
    monkeypatch.setattr(window, "_start_submitted_synthesis", lambda item: None)
    replies = []

    def handle(command):
        result = window._on_control_command(command)
        if command["action"] == "clear_announcements":
            QTimer.singleShot(0, dialog.accept)
        return result

    def request_sequence():
        for command in (
            {"action": "play_playlist", "playlist_id": 999},
            {"action": "play_playlist", "playlist_id": empty_id},
            {"action": "queue_announcement", "track_id": track.id, "text": "First"},
            {"action": "play_playlist", "playlist_id": playlist_id},
            {"action": "announcement_status"},
            {"action": "clear_announcements"},
        ):
            replies.append(json.loads(control.send_command(command)))

    server.handler = handle
    client = threading.Thread(target=request_sequence)
    client.start()
    timeout = QTimer(dialog)
    timeout.setSingleShot(True)
    timeout.timeout.connect(dialog.reject)
    timeout.start(6000)
    assert dialog.exec() == QDialog.DialogCode.Accepted
    timeout.stop()
    client.join(2)
    server.server.close()

    assert replies[0] == {"error": "Unknown playlist ID: 999"}
    assert replies[1] == {"error": f"Playlist is empty: {empty_id}"}
    assert replies[3] == {"state": "waiting_for_announcement"}
    assert replies[4] == {
        "deferred_track_id": track.id,
        "pending_count": 1,
        "preparing": True,
        "queued_track_ids": [track.id],
        "speaking": False,
    }
    assert replies[5] == {"cleared": 1}
    assert player.played == [track.path]


def test_playback_status_clears_stale_metadata_while_waiting_for_intro(window, monkeypatch):
    window, library, player = window
    previous, upcoming, _ = library.tracks()
    window.mpris = MprisService()
    window.mpris.callbacks["get_position"] = lambda: int(player.position * 1_000_000)

    def mpris_get(name):
        return window.mpris._on_get_property(
            None, None, None, "org.mpris.MediaPlayer2.Player", name
        ).unpack()

    monkeypatch.setattr(mcp_server, "_mpris_get", mpris_get)
    monkeypatch.setattr(window, "_start_submitted_synthesis", lambda item: None)
    window.play_track(previous)
    window._on_state_changed("stopped")
    assert json.loads(mcp_server.playback_status())["title"] == previous.title

    window._on_control_command(
        {"action": "queue_announcement", "track_id": upcoming.id, "text": "Coming up"}
    )
    assert window.play_track(upcoming, queue=[upcoming]) == {"state": "waiting_for_announcement"}
    assert json.loads(mcp_server.playback_status()) == {
        "status": "Stopped",
        "title": "",
        "artist": "",
        "album": "",
        "position_s": 0.0,
        "duration_s": 0.0,
        "remaining_s": 0.0,
    }
    assert window._on_control_command({"action": "clear_announcements"}) == {"cleared": 1}
    assert json.loads(mcp_server.playback_status())["title"] == upcoming.title
