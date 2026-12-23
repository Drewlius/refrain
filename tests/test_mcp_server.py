"""MCP playlist change notifications."""

import json
import logging
import sqlite3
from types import SimpleNamespace

import pytest

from refrain import mcp_server, tts_worker
from refrain.library import Library
from refrain.tags import Tags


class FakeLibrary:
    def get(self, track_id):
        return object() if track_id == 1 else None


@pytest.fixture
def library(tmp_path, monkeypatch):
    library = Library(tmp_path / "library.db")
    library._upsert("/music/track.mp3", Tags(title="Track"), 1.0, 100)
    monkeypatch.setattr(mcp_server, "_lib", lambda: library)
    yield library
    library.close()


def test_playlist_tools_notify_running_app(monkeypatch, library):
    sent = []
    monkeypatch.setattr(mcp_server, "send_command", sent.append)
    track_id = library.tracks()[0].id

    created = json.loads(mcp_server.create_playlist(" Favourites ", [track_id, track_id]))
    playlist_id = created["id"]
    added = json.loads(mcp_server.add_tracks_to_playlist(playlist_id, [track_id]))
    removed = json.loads(mcp_server.remove_tracks_from_playlist(playlist_id, [track_id, track_id]))
    deleted = json.loads(mcp_server.delete_playlist(playlist_id))

    assert created["name"] == "Favourites"
    assert created["tracks_added"] == 1
    assert "warning" in created
    assert added["added"] == 0
    assert "warning" in added
    assert removed["removed"] == 1
    assert "warning" in removed
    assert deleted == {"deleted": True, "playlist_id": playlist_id}
    assert sent == [{"action": "refresh_playlists"}] * 4


def test_playlist_errors_leave_database_unchanged(monkeypatch, library):
    sent = []
    monkeypatch.setattr(mcp_server, "send_command", sent.append)
    user_id = library.create_playlist("User playlist")
    track_id = library.tracks()[0].id
    for outcome in (
        mcp_server.create_playlist("Bad tracks", [track_id, 999]),
        mcp_server.create_playlist("User playlist", [track_id]),
        mcp_server.create_playlist(" "),
        mcp_server.add_tracks_to_playlist(user_id, [track_id]),
        mcp_server.remove_tracks_from_playlist(user_id, [track_id]),
        mcp_server.delete_playlist(user_id),
        mcp_server.add_tracks_to_playlist(999, [track_id]),
        mcp_server.remove_tracks_from_playlist(999, [track_id]),
    ):
        assert "error" in json.loads(outcome)
    missing = json.loads(mcp_server.delete_playlist(999))
    assert missing["deleted"] is False
    assert "error" in missing
    assert json.loads(mcp_server.list_playlists()) == [
        {"id": user_id, "name": "User playlist", "count": 0, "owned_by_mcp": False}
    ]
    assert sent == []


def test_playlist_tools_work_when_app_is_not_running(monkeypatch, library):

    def unavailable(command):
        raise ConnectionRefusedError("Refrain is not running")

    monkeypatch.setattr(mcp_server, "send_command", unavailable)
    assert json.loads(mcp_server.create_playlist("Offline"))["name"] == "Offline"


def test_playlist_refresh_failure_is_logged_but_does_not_fail(monkeypatch, caplog, library):

    def broken(command):
        raise RuntimeError("socket exploded")

    monkeypatch.setattr(mcp_server, "send_command", broken)
    with caplog.at_level(logging.WARNING, logger="refrain.mcp_server"):
        assert json.loads(mcp_server.create_playlist("Offline"))["name"] == "Offline"
    assert "Could not notify Refrain of playlist changes" in caplog.text


def test_native_announcement_queue_commands(monkeypatch):
    sent = []
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())

    def send(command):
        sent.append(command)
        replies = {
            "queue_announcement": {"queued_for_track": 1, "text": "Next up", "one_shot": True},
            "clear_announcements": {"cleared": 3 if command.get("track_id") else 0},
        }
        return json.dumps(replies[command["action"]])

    monkeypatch.setattr(mcp_server, "send_command", send)

    queued = json.loads(mcp_server.queue_announcement("Next up", 1))
    cleared_track = json.loads(mcp_server.clear_announcements(1))
    cleared_all = json.loads(mcp_server.clear_announcements())
    invalid = json.loads(mcp_server.queue_announcement("Missing", 999))

    assert queued == {"queued_for_track": 1, "text": "Next up", "one_shot": True}
    assert cleared_track == {"cleared": 3}
    assert cleared_all == {"cleared": 0}
    assert "error" in invalid
    assert sent == [
        {"action": "queue_announcement", "text": "Next up", "track_id": 1},
        {"action": "clear_announcements", "track_id": 1},
        {"action": "clear_announcements", "track_id": None},
    ]


def test_immediate_announcement_uses_app_playback_and_restore(monkeypatch):
    sent = []
    monkeypatch.setattr(
        tts_worker,
        "isolated_announcement",
        lambda text: ("reverb", "/tmp/announcement.wav", 1.25),
    )
    monkeypatch.setattr(
        mcp_server, "send_command", lambda command: sent.append(command) or '{"ok": true}'
    )

    result = json.loads(mcp_server.announce("Use app playback"))

    assert result == {"announced": "Use app playback", "engine": "reverb", "duration_s": 1.25}
    assert sent == [
        {"action": "ping"},
        {
            "action": "play_announcement",
            "wav": "/tmp/announcement.wav",
            "duration": 1.25,
        },
    ]


def test_mcp_startup_launches_gui_only_when_app_is_absent(monkeypatch):
    launched = []

    class FakePopen:
        def __init__(self, command, **kwargs):
            launched.append(command)

    monkeypatch.setattr(mcp_server.subprocess, "Popen", FakePopen)
    monkeypatch.setenv("APPIMAGE", "/home/user/Applications/Refrain.AppImage")
    monkeypatch.setattr(mcp_server.server, "run", lambda transport: None)

    running = {"value": False}

    def status(name):
        if running["value"]:
            return "Paused"
        raise RuntimeError("no app")

    monkeypatch.setattr(mcp_server, "_mpris_get", status)
    mcp_server.main()
    assert launched == [["/home/user/Applications/Refrain.AppImage"]]

    running["value"] = True
    launched.clear()
    mcp_server.main()
    assert launched == []


def test_reverb_setup_reports_missing_configuration(monkeypatch):
    from refrain import tts

    monkeypatch.setattr(tts, "engine_choice", lambda: "auto")
    monkeypatch.setattr(tts, "reverb_quality_configured", lambda: False)
    monkeypatch.setattr(
        mcp_server,
        "system_report",
        lambda: {
            "gpu": "Test GPU",
            "vram_gb": 16.0,
            "ram_gb": 32.0,
            "disk_free_gb": 100.0,
            "recommended_quality": "fp32",
        },
    )
    monkeypatch.setattr(
        tts,
        "reverb_config",
        lambda: {"reference": "", "transcript": "", "language": "en", "variant": "int8"},
    )
    result = json.loads(mcp_server.reverb_setup())
    assert result["configured"] is False
    assert result["reference_set"] is False
    assert result["quality_configured"] is False
    assert result["ready_to_test"] is False
    assert any("transcript" in step for step in result["steps"])
    assert not any("call announce" in step for step in result["steps"])
    assert any("starting quality" in step for step in result["steps"])

    monkeypatch.setattr(
        tts,
        "reverb_config",
        lambda: {
            "reference": "/tmp/ref.wav",
            "transcript": "Exact words.",
            "language": "en",
            "variant": "fp32",
        },
    )
    monkeypatch.setattr(tts, "reverb_quality_configured", lambda: True)
    result = json.loads(mcp_server.reverb_setup())
    assert result["configured"] is True
    assert result["quality_configured"] is True
    assert result["ready_to_test"] is True
    assert result["variant"] == "fp32"
    assert not any("starting quality" in step for step in result["steps"])
    assert any("Auto can fall back" in step for step in result["steps"])

    monkeypatch.setattr(tts, "engine_choice", lambda: "piper")
    result = json.loads(mcp_server.reverb_setup())
    assert result["configured"] is True
    assert result["ready_to_test"] is False
    assert not any("call announce" in step for step in result["steps"])


def test_reverb_setup_recommends_int8_without_gpu(monkeypatch):
    from refrain import tts

    monkeypatch.setattr(tts, "engine_choice", lambda: "reverb")
    monkeypatch.setattr(tts, "reverb_quality_configured", lambda: True)
    monkeypatch.setattr(
        tts,
        "reverb_config",
        lambda: {
            "reference": "/tmp/ref.wav",
            "transcript": "Exact words.",
            "language": "en",
            "variant": "fp32",
        },
    )
    monkeypatch.setattr(
        mcp_server,
        "system_report",
        lambda: {
            "gpu": None,
            "vram_gb": 0.0,
            "ram_gb": 8.0,
            "disk_free_gb": 100.0,
            "recommended_quality": "int8",
        },
    )
    result = json.loads(mcp_server.reverb_setup())
    assert result["system"]["recommended_quality"] == "int8"
    assert any("CPU" in step for step in result["steps"])


def test_reverb_configure_sets_quality_and_rejects_unknown(monkeypatch):
    from refrain import tts

    saved = []
    monkeypatch.setattr(
        tts, "set_reverb_settings", lambda **kwargs: saved.append(kwargs) or {"variant": "int4"}
    )
    assert json.loads(mcp_server.reverb_configure(variant="int4")) == {
        "updated": {"variant": "int4"},
        "applies": "next announcement",
    }
    assert saved == [{"variant": "int4", "engine": None, "reference": None, "transcript": None}]

    def reject(**kwargs):
        raise ValueError("Unknown Reverb model quality: bogus. Valid: int4, int8, fp16, fp32")

    monkeypatch.setattr(tts, "set_reverb_settings", reject)
    assert "error" in json.loads(mcp_server.reverb_configure(variant="bogus"))


def test_blocking_wait_tool_is_not_exposed():
    assert not hasattr(mcp_server, "wait_for_track_end")


def test_removed_tools_are_not_exposed():
    assert not hasattr(mcp_server, "play_file")
    assert not hasattr(mcp_server, "library_stats")


def test_playback_control_uses_mpris_methods(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_mpris_call", lambda method: calls.append(method))

    assert json.loads(mcp_server.playback_control(mcp_server.PlaybackMethod.PLAY_PAUSE)) == {
        "ok": "PlayPause"
    }
    assert json.loads(mcp_server.playback_control(mcp_server.PlaybackMethod.NEXT)) == {"ok": "Next"}
    assert calls == ["PlayPause", "Next"]
    with pytest.raises(ValueError):
        mcp_server.PlaybackMethod("play_or_pause")


def test_app_status_checks_mpris_and_control(monkeypatch):
    sent = []
    monkeypatch.setattr(mcp_server, "_mpris_get", lambda name: "Paused")
    monkeypatch.setattr(
        mcp_server, "send_command", lambda command: sent.append(command) or '{"ok": true}'
    )

    result = json.loads(mcp_server.app_status())

    assert result == {"running": True, "ready": True, "playback_status": "Paused"}
    assert sent == [{"action": "ping"}]


def test_start_app_launches_only_when_absent(monkeypatch):
    launched = []
    monkeypatch.setattr(mcp_server, "_launch_gui", lambda: launched.append(True))
    monkeypatch.setattr(mcp_server, "app_status", lambda: json.dumps({"running": False}))
    assert json.loads(mcp_server.start_app()) == {"state": "starting"}
    assert launched == [True]

    launched.clear()
    monkeypatch.setattr(
        mcp_server, "app_status", lambda: json.dumps({"running": True, "playback_status": "Paused"})
    )
    assert json.loads(mcp_server.start_app()) == {
        "started": False,
        "running": True,
        "playback_status": "Paused",
    }
    assert launched == []


def test_track_responses_include_play_counts(monkeypatch):
    track = SimpleNamespace(
        id=1,
        title="Song",
        artist="Artist",
        album="Album",
        genre="Genre",
        year="2020",
        duration=100.0,
        path="/song.mp3",
    )

    class LibraryWithCounts(FakeLibrary):
        def tracks(self, query):
            return [track]

        def play_counts(self):
            return {1: (3, 123)}

    monkeypatch.setattr(mcp_server, "_lib", lambda: LibraryWithCounts())
    result = json.loads(mcp_server.search_tracks("Song"))

    assert result["tracks"][0]["plays"] == 3
    assert result["total"] == 1
    assert json.loads(mcp_server.search_tracks("Song", offset=1, compact=True)) == {
        "tracks": [],
        "total": 1,
        "offset": 1,
    }
    compact = json.loads(mcp_server.search_tracks("Song", compact=True))
    assert compact["tracks"] == [{"id": 1, "title": "Song", "artist": "Artist", "album": "Album"}]


@pytest.mark.parametrize(
    "reply",
    [
        {"error": "Unknown playlist ID: 3"},
        {"error": "Playlist is empty: 3"},
        {"state": "waiting_for_announcement"},
        {"state": "started"},
    ],
)
def test_play_playlist_returns_gui_result(monkeypatch, reply):
    def send(command):
        assert command == {"action": "play_playlist", "playlist_id": 3, "shuffle": True}
        return json.dumps(reply)

    monkeypatch.setattr(mcp_server, "send_command", send)
    expected = reply if "error" in reply else {"playlist_id": 3, **reply}
    assert json.loads(mcp_server.play_playlist(3, shuffle=True)) == expected


def test_announcement_batch_validates_before_sending(monkeypatch):
    sent = []
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())

    def send(command):
        sent.append(command)
        return json.dumps(
            {
                "announcements": [
                    {"queued_for_track": entry["track_id"], "text": entry["text"], "one_shot": True}
                    for entry in command["entries"]
                ]
            }
        )

    monkeypatch.setattr(mcp_server, "send_command", send)
    entries = [{"track_id": 1, "text": "First"}, {"track_id": 1, "text": "Second"}]
    assert "error" in json.loads(
        mcp_server.queue_announcements([*entries, {"track_id": 999, "text": "Invalid"}])
    )
    assert sent == []
    result = json.loads(mcp_server.queue_announcements(entries))
    assert [entry["text"] for entry in result["announcements"]] == ["First", "Second"]
    assert sent == [{"action": "queue_announcements", "entries": entries}]


def test_announce_validates_before_synthesis(monkeypatch):
    def unavailable(command):
        assert command == {"action": "ping"}
        raise ConnectionRefusedError("App unavailable")

    monkeypatch.setattr(mcp_server, "send_command", unavailable)
    monkeypatch.setattr(
        tts_worker, "isolated_announcement", lambda text: pytest.fail("synthesized")
    )
    assert "empty" in json.loads(mcp_server.announce(" "))["error"]
    assert json.loads(mcp_server.announce("Hello"))["error"] == "App unavailable"


def test_existing_playlists_migrate_as_protected(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("CREATE TABLE playlists (id INTEGER PRIMARY KEY, name TEXT UNIQUE)")
        connection.execute("INSERT INTO playlists VALUES (7, 'Existing playlist')")
    connection.close()

    library = Library(path)
    try:
        monkeypatch.setattr(mcp_server, "_lib", lambda: library)
        assert "error" in json.loads(mcp_server.delete_playlist(7))
        existing = json.loads(mcp_server.list_playlists())[0]
        assert existing["id"] == 7
        assert existing["owned_by_mcp"] is False
    finally:
        library.close()
