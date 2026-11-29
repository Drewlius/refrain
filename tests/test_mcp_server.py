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
