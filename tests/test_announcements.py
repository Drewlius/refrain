"""Native track-start announcement queue tests."""

from types import SimpleNamespace

from refrain.ui.main_window import MainWindow


class DummyWindow:
    def __init__(self):
        self._pending_announcements = {}
        self._announcement_backlog = []
        self.starts = 0

    def _start_next_queued_announcement(self):
        self.starts += 1


def item(track_id, text):
    return {"track_id": track_id, "text": text, "duck": True}


def test_track_start_consumes_only_that_tracks_announcements():
    window = DummyWindow()
    window._pending_announcements[5] = [item(5, "first"), item(5, "second")]
    window._pending_announcements[6] = [item(6, "other")]

    MainWindow._trigger_queued_announcements(window, SimpleNamespace(id=5))

    assert [entry["text"] for entry in window._announcement_backlog] == ["first", "second"]
    assert 5 not in window._pending_announcements
    assert len(window._pending_announcements[6]) == 1
    assert window.starts == 1

    MainWindow._trigger_queued_announcements(window, SimpleNamespace(id=5))
    assert len(window._announcement_backlog) == 2
    assert window.starts == 1


def test_clear_announcements_by_track_and_all():
    window = DummyWindow()
    window._pending_announcements = {5: [item(5, "pending")], 6: [item(6, "other")]}
    window._announcement_backlog = [item(5, "waiting"), item(6, "other")]

    MainWindow._clear_queued_announcements(window, 5)
    assert list(window._pending_announcements) == [6]
    assert [entry["track_id"] for entry in window._announcement_backlog] == [6]

    MainWindow._clear_queued_announcements(window)
    assert window._pending_announcements == {}
    assert window._announcement_backlog == []
