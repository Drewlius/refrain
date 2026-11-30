"""MCP playlist change notifications."""

import json

from refrain import control, mcp_server


class FakeLibrary:
    def __init__(self):
        self.added = None
        self.deleted = None

    def create_playlist(self, name):
        return 7

    def add_to_playlist(self, playlist_id, track_ids):
        self.added = (playlist_id, track_ids)

    def delete_playlist(self, playlist_id):
        self.deleted = playlist_id

    def get(self, track_id):
        return object() if track_id == 1 else None


def test_playlist_tools_notify_running_app(monkeypatch):
    library = FakeLibrary()
    sent = []
    monkeypatch.setattr(mcp_server, "_lib", lambda: library)
    monkeypatch.setattr(control, "send_command", sent.append)

    created = json.loads(mcp_server.create_playlist("Favourites", [1, 2]))
    added = json.loads(mcp_server.add_tracks_to_playlist(7, [3]))
    deleted = json.loads(mcp_server.delete_playlist(7))

    assert created == {"id": 7, "name": "Favourites", "tracks_added": 2}
    assert library.added == (7, [3])
    assert library.deleted == 7
    assert added == {"added": 1}
    assert deleted == {"deleted": 7}
    assert sent == [{"action": "refresh_playlists"}] * 3


def test_playlist_tools_work_when_app_is_not_running(monkeypatch):
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())

    def unavailable(command):
        raise ConnectionRefusedError("Refrain is not running")

    monkeypatch.setattr(control, "send_command", unavailable)
    assert json.loads(mcp_server.create_playlist("Offline"))["id"] == 7


def test_native_announcement_queue_commands(monkeypatch):
    sent = []
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())
    monkeypatch.setattr(control, "send_command", sent.append)

    queued = json.loads(mcp_server.queue_announcement("Next up", 1))
    cleared_track = json.loads(mcp_server.clear_announcements(1))
    cleared_all = json.loads(mcp_server.clear_announcements())
    invalid = json.loads(mcp_server.queue_announcement("Missing", 999))

    assert queued == {"queued_for_track": 1, "text": "Next up", "one_shot": True}
    assert cleared_track == {"cleared": 1}
    assert cleared_all == {"cleared": "all"}
    assert "error" in invalid
    assert sent == [
        {"action": "queue_announcement", "text": "Next up", "track_id": 1, "duck": True},
        {"action": "clear_announcements", "track_id": 1},
        {"action": "clear_announcements", "track_id": None},
    ]
