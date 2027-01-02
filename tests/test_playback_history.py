"""Playback-order history and Recent Plays view tests."""

import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QDialogButtonBox, QLabel

from refrain import control, mcp_server
from refrain.library import Library
from refrain.mpris import MprisService
from refrain.tags import Tags
from refrain.ui import covers, main_window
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
    window.hide()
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

    assert window.views.currentWidget() is window.table
    assert [track.title for track in window.model.tracks] == ["A", "B", "A"]

    window._row_activated(window.model.index(1, 0))
    assert window._current.id == b.id
    assert player.played[-1] == b.path
    assert [track.id for track in window._queue] == [a.id, b.id, a.id]


def test_recent_plays_empty_state_does_not_start_playback(window):
    window, _library, player = window

    window.show_view("recent")

    assert not window.model.tracks
    assert window.empty_label.text() == "No recent plays yet."
    window.play_pause()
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


def test_repeat_once_replays_one_track_then_advances(window):
    window, library, _player = window
    tracks = library.tracks()
    window.play_track(tracks[0], queue=tracks)

    window.repeat_button.click()
    assert window.repeat_button.isChecked()
    window.repeat_button.click()
    assert not window.repeat_button.isChecked()
    assert window.repeat_button.property("repeatOnce")

    window.next_track(automatic=True)
    assert window._current is tracks[0]
    assert not window.repeat_button.property("repeatOnce")
    window.next_track(automatic=True)
    assert window._current is tracks[1]


def test_previous_restarts_then_uses_playback_history(window):
    window, library, player = window
    tracks = library.tracks()
    window.play_track(tracks[0], queue=tracks)
    window.play_track(tracks[1])
    player.position = 10

    window.previous_track()
    assert window._current is tracks[1]
    assert player.seeks == [0]

    # The previous position can still be reported just after seeking.
    player.position = 10
    window.previous_track()
    assert window._current is tracks[0]


def test_music_views_filter_and_sort_qualified_plays(window):
    window, library, _player = window
    first, second, third = library.tracks()
    library.record_play(first.id)
    library.record_play(third.id)
    library.record_play(third.id)

    window.show_view("top")
    assert [track.id for track in window.model.tracks] == [third.id, first.id]
    window.show_view("least")
    assert [track.id for track in window.model.tracks] == [second.id, first.id, third.id]
    window.show_view("tracks")
    window.search.setText('artist:"Artist" title:B album:Album')
    assert [track.id for track in window.model.tracks] == [second.id]
    window.search.clear()
    window.table.horizontalHeader().sectionClicked.emit(0)
    window.table.horizontalHeader().sectionClicked.emit(0)
    assert [track.id for track in window.model.tracks] == [third.id, second.id, first.id]


def test_mcp_playlist_plays_without_being_shown(window):
    window, library, player = window
    track = library.tracks()[0]
    hidden, _ = library.create_playlist("DJ Set", [track.id], owned_by_mcp=True)
    visible = library.create_playlist("Favourites")
    window.refresh_playlists()

    assert window.playlists_list.count() == 1
    assert window.playlists_list.item(0).data(Qt.UserRole) == visible
    window.show_view("artists")
    assert window._on_control_command({"action": "play_playlist", "playlist_id": hidden}) == {
        "state": "started"
    }
    assert window.views.currentWidget() is window.artists_list
    assert player.played == [track.path]


def test_albums_opens_the_original_artwork_wall(window):
    window, _library, _player = window
    window.show_view("albums")
    grid = window.albums_grid
    assert window.views.currentWidget() is grid
    assert grid.iconSize() == QSize(150, 150)
    assert grid.gridSize().height() == 216
    assert grid.gridSize().width() >= 186
    assert grid.item(0).text() == "Album\nArtist"
    deadline = time.monotonic() + 5
    while grid.item(0).icon().isNull() and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.01)
    assert not grid.item(0).icon().isNull()
    window._album_activated(grid.item(0))
    assert window.views.currentWidget() is window.table
    assert len(window.model.tracks) == 3


def test_album_wall_fills_the_window_width(window):
    window, library, _player = window
    for number in range(12):
        library._upsert(
            f"/music/Wall {number}.mp3",
            Tags(title=f"Wall {number}", album=f"Wall Album {number}", artist="Wall Artist"),
            1.0,
            100,
        )
    window.show()
    window.show_view("albums")
    grid = window.albums_grid
    assert grid.count() >= 12

    def right_gap():
        rects = [grid.visualItemRect(grid.item(i)) for i in range(grid.count())]
        return (
            grid.viewport().width()
            - 1
            - max(r.right() for r in rects)
            - min(r.left() for r in rects)
        )

    QTest.qWait(150)
    initial_size = grid.gridSize()
    for width in (1000, 1100, 1200, 1300):
        window.resize(width, 700)
        _app.processEvents()
        assert grid.gridSize() == initial_size

    for width in (900, 1250, 1600):
        window.resize(width, 700)
        QTest.qWait(150)
        assert right_gap() <= 24

    window._apply_zoom(150)
    QTest.qWait(150)
    assert right_gap() <= 24


def test_album_wall_is_kept_when_leaving_and_returning(window):
    window, _library, _player = window
    window.show_view("albums")
    first_item = window.albums_grid.item(0)
    assert first_item is not None

    window.show_view("tracks")
    window.show_view("albums")

    assert window.albums_grid.item(0) is first_item


def test_album_wall_and_track_background_share_disk_cache(window, tmp_path, monkeypatch):
    window, library, _player = window
    audio = tmp_path / "Cover Track.flac"
    audio.touch()
    library._upsert(str(audio), Tags(album="Cached Album", artist="Cover Artist"), 1.0, 0)
    image_path = tmp_path / "cover.png"
    image = QImage(16, 16, QImage.Format_RGB32)
    image.fill(0xFFFF0000)
    assert image.save(str(image_path))
    data = image_path.read_bytes()
    cache = tmp_path / "covers"
    reads = []
    monkeypatch.setattr(covers, "_CACHE_DIR", cache)
    monkeypatch.setattr(covers, "_SOURCE_CACHE", {})
    monkeypatch.setattr(covers, "_SCALED_CACHE", {})
    monkeypatch.setattr(covers, "read_cover", lambda path: reads.append(path) or data)
    window.show()
    window.search.setText("Cached Album")

    for _ in range(2):
        window.show_view("albums")
        assert window._cover_pool.waitForDone(3000)
        _app.processEvents()
        item = window.albums_grid.item(0)
        assert item.icon().pixmap(150, 150).toImage().pixelColor(75, 75).name() == "#ff0000"
        window.show_view("tracks")
        covers._SOURCE_CACHE.clear()
        covers._SCALED_CACHE.clear()

    window._current = window.model.tracks[0]
    window.table.configure_background(True, 100, 30)
    MainWindow._update_track_background(window)
    assert window.table._background_scaled.pixelColor(0, 0).name() == "#ff0000"
    assert reads == [str(audio)]
    assert [file.read_bytes() for file in cache.glob("*.cover")] == [data]


@pytest.mark.parametrize("view_name", ["tracks", "artists"])
def test_headers_fill_the_pane_until_a_column_is_resized(window, view_name):
    window, _library, _player = window
    window.show()
    window.show_view(view_name)
    view = window.views.currentWidget()
    header = view.horizontalHeader() if view_name == "tracks" else view.header()

    def settle_layout():
        _app.processEvents()
        _app.processEvents()

    for width in (1100, 1500, 1250):
        window.resize(width, 700)
        settle_layout()
        assert header.length() == view.viewport().width()

    window._apply_zoom(125)
    settle_layout()
    assert header.length() == view.viewport().width()
    window._apply_zoom(100)
    settle_layout()

    if view_name == "tracks":
        view.setColumnHidden(4, False)
        settle_layout()
        assert header.length() == view.viewport().width()
        view.setColumnHidden(4, True)
        settle_layout()
        assert header.length() == view.viewport().width()

    header.moveSection(0, 1)
    assert header.visualIndex(0) == 1
    section = header.logicalIndex(header.count() - 1)
    before = header.sectionSize(section)
    end = header.sectionViewportPosition(section) + before - 1
    middle = header.viewport().height() // 2
    grip = QPoint(end, middle)
    destination = grip - QPoint(18, 0)
    QTest.mousePress(header.viewport(), Qt.LeftButton, Qt.NoModifier, grip)
    QTest.mouseMove(header.viewport(), destination)
    QTest.mouseRelease(header.viewport(), Qt.LeftButton, Qt.NoModifier, destination)
    settle_layout()
    assert header.sectionSize(section) == before - 18
    window.resize(1500, 700)
    settle_layout()
    assert header.sectionSize(section) == before - 18
    assert header.visualIndex(0) == 1
    window._apply_zoom(125)
    settle_layout()
    assert header.sectionSize(section) == round((before - 18) * 1.25)


@pytest.mark.parametrize("view_name", ["tracks", "albums", "artists"])
def test_multi_selection_adds_all_selected_tracks_to_playlist(window, view_name):
    window, library, _player = window
    for number in range(1, 4):
        library._upsert(
            f"/music/Track {number}.mp3",
            Tags(title=f"Track {number}", album=f"Set {number}", artist=f"Band {number}"),
            1.0,
            100,
        )
    playlist_id = library.create_playlist("Selection")
    window.show()
    window.show_view(view_name)
    view = window.views.currentWidget()
    _app.processEvents()

    def click(row, modifier=Qt.NoModifier, button=Qt.LeftButton):
        pos = view.visualRect(view.model().index(row, 0)).center()
        QTest.mouseClick(view.viewport(), button, modifier, pos)
        return pos

    click(0)
    click(2, Qt.ControlModifier)
    assert {row.row() for row in view.selectionModel().selectedRows()} == {0, 2}
    click(0)
    click(2, Qt.ShiftModifier)
    window.refresh_library(preserve_selection=True)
    _app.processEvents()
    pos = click(2, button=Qt.RightButton)
    assert {row.row() for row in view.selectionModel().selectedRows()} == {0, 1, 2}

    if view_name == "tracks":
        expected = [track.id for track in window.model.tracks[:3]]
        menu = window._build_table_menu(pos)
    else:
        groups = (
            ("Artist", "Band 1", "Band 2")
            if view_name == "artists"
            else ("Album", "Set 1", "Set 2")
        )
        expected = [
            track.id
            for track in library.tracks()
            if (track.artist if view_name == "artists" else track.album) in groups
        ]
        menu = window._build_group_menu(view, pos)
    library.add_to_playlist(playlist_id, expected[:1])
    add = next(action.menu() for action in menu.actions() if action.text() == "Add to Playlist")
    next(action for action in add.actions() if action.text() == "Selection").trigger()
    assert {track.id for track in library.playlist_tracks(playlist_id)} == set(expected)
    assert f"Added {len(expected) - 1}" in window.playlist_feedback.text()
    assert "1 already" in window.playlist_feedback.text()
    if view_name != "tracks":
        window.settings.setValue("library/confirm_remove", False)
        remove = next(action for action in menu.actions() if "from Library" in action.text())
        remove.trigger()
        assert {track.id for track in library.tracks()}.isdisjoint(expected)


def test_album_and_artist_tracks_do_not_fill_the_search_box(window):
    window, library, _player = window
    library._upsert(
        "/music/Other.mp3",
        Tags(title="Other", artist="Someone Else", album="Other Album"),
        1.0,
        100,
    )
    window.show_view("albums")
    album_item = next(
        window.albums_grid.item(row)
        for row in range(window.albums_grid.count())
        if window.albums_grid.item(row).text().startswith("Album\n")
    )
    window._album_activated(album_item)
    assert window.search.text() == ""
    assert {track.title for track in window.model.tracks} == {"A", "B", "C"}

    window.show_view("tracks")
    assert window.search.text() == ""
    assert len(window.model.tracks) == 4

    window.show_view("artists")
    artist_item = window.artists_list.topLevelItem(0)
    window._artist_activated(artist_item)
    assert window.search.text() == ""
    assert window.model.tracks


def test_mouse_back_and_forward_buttons_move_through_views(window):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    window, _library, _player = window
    window.show_view("albums")
    album_item = window.albums_grid.item(0)
    window._album_activated(album_item)
    assert window._view_key == "tracks"
    assert window.model.tracks

    back = QMouseEvent(
        QEvent.MouseButtonPress, QPointF(5, 5), Qt.BackButton, Qt.BackButton, Qt.NoModifier
    )
    assert window.eventFilter(window.table.viewport(), back)
    assert window._view_key == "albums"
    assert window.views.currentWidget() is window.albums_grid

    forward = QMouseEvent(
        QEvent.MouseButtonPress,
        QPointF(5, 5),
        Qt.ForwardButton,
        Qt.ForwardButton,
        Qt.NoModifier,
    )
    assert window.eventFilter(window.table.viewport(), forward)
    assert window._view_key == "tracks"
    assert window.search.text() == ""
    assert window.model.tracks

    window.go_back()
    assert window._view_key == "albums"


def test_favorites_heart_and_persistent_nav_entry(window):
    window, library, _player = window
    track = library.tracks()[0]
    assert list(window._nav_buttons) == [
        "tracks",
        "albums",
        "artists",
        "favorites",
        "recent",
        "top",
        "least",
    ]
    window.play_track(track, queue=library.tracks())
    assert window.favorite_button.isEnabled()
    assert not window.favorite_button.isChecked()

    window._toggle_favorite()
    assert library.is_favorite(track.id)
    assert window.favorite_button.isChecked()
    assert window.favorite_button.text() == ""
    assert not window.favorite_button.icon().isNull()
    assert not window.quick_add_button.icon().isNull()
    assert "Favorites" in window.playlist_feedback.text()

    window.show_view("favorites")
    assert [item.id for item in window.model.tracks] == [track.id]
    assert "Favorites" in window.playlist_feedback.text()
    window._clear_playlist_feedback()
    assert window.playlist_feedback.text() == ""
    assert window.track_totals.text().startswith("1 tracks · ")

    window._toggle_favorite()
    assert not library.is_favorite(track.id)
    assert window.model.tracks == []
    assert window.track_totals.text().startswith("0 tracks · ")


def test_quick_add_menu_includes_existing_and_new_playlist(window, monkeypatch):
    window, library, _player = window
    track = library.tracks()[0]
    playlist_id = library.create_playlist("Existing")
    window.play_track(track, queue=library.tracks())

    menu = window._quick_add_menu(track)
    assert [action.text() for action in menu.actions()] == ["Existing", "", "New Playlist…"]
    next(action for action in menu.actions() if action.text() == "Existing").trigger()
    assert [item.id for item in library.playlist_tracks(playlist_id)] == [track.id]

    created = {}

    def create_quick_new():
        created["id"] = library.create_playlist("Quick New")
        return created["id"]

    monkeypatch.setattr(window, "new_playlist", create_quick_new)
    window._add_to_new_playlist([track.id])
    assert [item.id for item in library.playlist_tracks(created["id"])] == [track.id]


def test_delete_playlist_cancels_and_keeps_playlist(window, monkeypatch):
    window, library, _player = window
    playlist_id = library.create_playlist("Keep Me")
    seen = {}

    def fake_exec(dialog):
        seen["title"] = dialog.windowTitle()
        seen["default"] = (
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).isDefault()
        )
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    window._delete_playlist(playlist_id)
    assert seen["title"] == "Delete Playlist"
    assert seen["default"]
    assert [item["id"] for item in library.playlists()] == [playlist_id]
    assert window.settings.value("playlists/confirm_delete", True, type=bool) is True


def test_delete_key_requires_confirmation_even_with_old_preference(window):
    window, library, _player = window
    playlist_id = library.create_playlist("Delete Me")

    window.settings.setValue("playlists/confirm_delete", False)
    window.show()
    window.show_playlist(playlist_id)
    window.refresh_playlists()
    window.playlists_list.setCurrentRow(0)
    window.playlists_list.setFocus()
    _app.processEvents()
    seen = []

    def confirm():
        dialog = _app.activeModalWidget()
        if dialog:
            seen.append(dialog.windowTitle())
            buttons = dialog.findChild(QDialogButtonBox)
            for button in buttons.buttons():
                if buttons.buttonRole(button) == QDialogButtonBox.DestructiveRole:
                    button.click()
                    return
            dialog.reject()

    QTimer.singleShot(0, confirm)
    QTest.keyClick(window.playlists_list, Qt.Key_Delete)
    _app.processEvents()
    assert seen == ["Delete Playlist"]
    assert library.playlists() == []


def test_reset_confirmation_prompts_restores_library_prompt(window, monkeypatch):
    window, _library, _player = window
    window.settings.setValue("library/confirm_remove", False)
    window.settings_dialog = window
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *args, **kwargs: None)
    window._reset_confirmation_prompts()
    assert window.settings.value("library/confirm_remove", True, type=bool) is True


def test_add_to_library_scans_selected_path(window, monkeypatch, tmp_path):
    window, _library, _player = window
    scanned = []

    monkeypatch.setattr(window, "_start_scan", scanned.append)

    def fake_exec(dialog):
        dialog.folder = str(tmp_path)
        return QDialog.Accepted

    monkeypatch.setattr(main_window._LibrarySourceDialog, "exec", fake_exec)
    window.add_to_library()
    assert scanned == [[str(tmp_path)]]

    scanned.clear()
    monkeypatch.setattr(main_window._LibrarySourceDialog, "exec", lambda self: QDialog.Rejected)
    window.add_to_library()
    assert scanned == []


def _library_source_dialog(window, tmp_path):
    dialog = main_window._LibrarySourceDialog(window, str(tmp_path))
    dialog.show()
    _app.processEvents()
    return dialog


def _click_source(dialog, path):
    dialog.setViewMode(main_window.QFileDialog.Detail)
    view = dialog.findChild(main_window.QAbstractItemView, "treeView")
    QTest.qWait(50)
    index = view.model().index(str(path))
    rect = view.visualRect(index)
    assert rect.isValid()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect.center())
    _app.processEvents()


def test_library_source_dialog_selected_folder(window, tmp_path):
    window, _library, _player = window
    music_dir = tmp_path / "Music"
    music_dir.mkdir()
    dialog = _library_source_dialog(window, tmp_path)
    _click_source(dialog, music_dir)
    dialog.folder_button.click()
    assert dialog.result() == QDialog.Accepted
    assert dialog.folder == str(music_dir)


def test_library_source_dialog_current_folder(window, tmp_path):
    window, _library, _player = window
    music_dir = tmp_path / "Music"
    music_dir.mkdir()
    dialog = _library_source_dialog(window, tmp_path)
    dialog.setDirectory(str(music_dir))
    dialog.folder_button.click()
    assert dialog.result() == QDialog.Accepted
    assert dialog.folder == str(music_dir)


def test_library_source_dialog_open_file(window, tmp_path):
    window, _library, _player = window
    song = tmp_path / "Song.mp3"
    song.write_bytes(b"")
    dialog = _library_source_dialog(window, tmp_path)
    _click_source(dialog, song)
    dialog.accept()
    assert dialog.result() == QDialog.Accepted
    assert dialog.selectedFiles() == [str(song)]
    assert dialog.folder is None


def test_scan_progress_keeps_layout_stable(window):
    window, _library, _player = window
    window.show()
    _app.processEvents()
    sizes = set()
    for i in range(100):
        name = ("long track " * 20 if i % 2 else "a") + ".mp3"
        window._scan_progress(i, 100, name)
        _app.processEvents()
        sizes.add((window.width(), window.height(), window.table.height(), window.play_button.y()))
        assert name in window.playlist_feedback.toolTip()
    assert len(sizes) == 1


def test_sidebar_bottom_actions_are_themed_icons(window):
    window, _library, _player = window
    assert list(window.side_action_buttons) == ["settings", "equalizer", "folder", "rescan"]
    assert [button.toolTip() for button in window.side_action_buttons.values()] == [
        "settings",
        "Equalizer",
        "Add to Library",
        "Sync Library",
    ]
    for button in window.side_action_buttons.values():
        assert button.text() == ""
        assert not button.icon().isNull()
    assert window.side_footer.objectName() == "sideFooter"
    assert window.new_playlist_button.text() == ""
    assert not window.new_playlist_button.icon().isNull()
    assert window.new_playlist_button.toolTip() == "New playlist"
    window.show()
    _app.processEvents()
    buttons = list(window.side_action_buttons.values())
    group_center = (buttons[0].geometry().left() + buttons[-1].geometry().right()) / 2
    assert abs(group_center - window.side_footer.width() / 2) <= 2
    footer_bottom = window.side_footer.mapTo(window, QPoint(0, window.side_footer.height())).y()
    assert window.height() - footer_bottom <= 8
    assert not window.statusBar().isVisible()


def test_icons_remain_visible_when_pressed_and_focused(window):
    window, library, _player = window
    window.settings.setValue("theme", "Catppuccin Mocha")
    window._apply_zoom(112)
    window.resize(1580, 1050)
    window.show()
    window.play_track(library.tracks()[0])
    _app.processEvents()

    def assert_visible(button):
        _app.processEvents()
        rect = button.rect().adjusted(6, 6, -6, -6)
        rect.moveTopLeft(button.mapTo(window, rect.topLeft()))
        image = window.grab(rect).toImage()
        values = [
            image.pixelColor(x, y).lightness()
            for y in range(image.height())
            for x in range(image.width())
        ]
        assert max(values) - min(values) > 60, button.toolTip()

    for button in (
        window.new_playlist_button,
        window.quick_add_button,
        window.favorite_button,
        *window.side_action_buttons.values(),
    ):
        button.blockSignals(True)
        QTest.mousePress(button, Qt.LeftButton)
        assert_visible(button)
        QTest.mouseRelease(button, Qt.LeftButton)
        button.blockSignals(False)
        QTest.mouseMove(window.table)
        button.setFocus()
        assert_visible(button)


def test_playlist_selection_moves_the_highlight_off_the_nav_buttons(window):
    window, library, _player = window
    playlist_id = library.create_playlist("new for test")
    window.refresh_playlists()
    window.show_view("albums")
    assert window._nav_buttons["albums"].isChecked()
    item = window.playlists_list.item(0)
    rect = window.playlists_list.visualItemRect(item)
    QTest.mouseClick(window.playlists_list.viewport(), Qt.LeftButton, pos=rect.center())
    _app.processEvents()
    assert window._view_playlist == playlist_id
    assert not any(button.isChecked() for button in window._nav_buttons.values())
    window.show_view("tracks")
    assert window._nav_buttons["tracks"].isChecked()
    assert not window.playlists_list.selectedItems()


def test_playlists_list_fills_the_sidebar_to_the_footer(window):
    window, library, _player = window
    for number in range(8):
        library.create_playlist(f"List {number}")
    window.refresh_playlists()
    window.resize(1100, 900)
    window.show()
    _app.processEvents()
    _app.processEvents()
    list_geometry = window.playlists_list.geometry()
    assert list_geometry.height() > 180
    assert list_geometry.bottom() <= window.side_footer.geometry().top()
    window.close()


def test_announcement_ducks_music_around_a_constant_voice_level(window, monkeypatch):
    window, _library, player = window
    events = []
    monkeypatch.setattr(player, "set_volume", lambda value: events.append(("music", round(value))))
    monkeypatch.setattr(
        main_window, "play_wav", lambda wav, volume: events.append(("voice", volume))
    )
    window._dj_preferences = {"voice_volume": 75, "duck_volume": 25}
    window.volume.setValue(80)
    events.clear()

    window._begin_announcement([{"track_id": 1, "wav": "/tmp/dj.wav", "duration": 1.0}])
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        _app.processEvents()
        if ("voice", 75) in events and not window._announcement_active:
            break
        time.sleep(0.02)

    voice_at = events.index(("voice", 75))
    music = [value for kind, value in events if kind == "music"]
    assert [value for kind, value in events if kind == "voice"] == [75]
    assert min(music) == 25
    assert music.index(25) < voice_at
    assert events[-1] == ("music", 80)
    assert not window._announcement_active


def test_remove_selected_tracks_uses_one_confirmation_and_keeps_files(window, tmp_path):
    window, library, _player = window
    paths = [tmp_path / f"Batch {number}.mp3" for number in range(3)]
    for path in paths:
        path.write_bytes(b"test fixture")
        library._upsert(str(path), Tags(title=path.stem), 1.0, 100)
    window.show()
    window.search.setText("Batch")
    _app.processEvents()
    table = window.table
    position = [table.visualRect(window.model.index(row, 0)).center() for row in range(3)]
    QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, position[0])
    QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, position[2])
    menu = window._build_table_menu(position[2])
    remove = next(action for action in menu.actions() if action.text() == "Remove from Library…")
    confirmed = []

    def choose(button_role):
        dialog = _app.activeModalWidget()
        confirmed.append(dialog.findChild(QLabel).text())
        prevent, _dont_ask = dialog.findChildren(QCheckBox)
        prevent.setChecked(True)
        dialog.findChild(QDialogButtonBox).button(button_role).click()

    QTimer.singleShot(0, lambda: choose(QDialogButtonBox.No))
    remove.trigger()
    assert len(window.model.tracks) == 3

    QTimer.singleShot(0, lambda: choose(QDialogButtonBox.Yes))
    remove.trigger()
    assert confirmed == ["Remove 2 tracks from the library?"] * 2
    assert [track.path for track in window.model.tracks] == [str(paths[1])]
    assert library.excluded_paths() == [str(paths[0]), str(paths[2])]
    assert all(path.is_file() for path in paths)
