"""MCP playlist change notifications."""

import json
import logging
from types import SimpleNamespace

import pytest

from refrain import mcp_server, tts_worker


class FakeLibrary:
    def __init__(self):
        self.added = None
        self.removed = None
        self.deleted = None

    def create_playlist(self, name):
        return 7

    def add_to_playlist(self, playlist_id, track_ids):
        self.added = (playlist_id, track_ids)

    def remove_from_playlist(self, playlist_id, track_ids):
        self.removed = (playlist_id, track_ids)

    def delete_playlist(self, playlist_id):
        self.deleted = playlist_id

    def get(self, track_id):
        return object() if track_id == 1 else None


def test_playlist_tools_notify_running_app(monkeypatch):
    library = FakeLibrary()
    sent = []
    monkeypatch.setattr(mcp_server, "_lib", lambda: library)
    monkeypatch.setattr(mcp_server, "send_command", sent.append)

    created = json.loads(mcp_server.create_playlist("Favourites", [1, 2]))
    added = json.loads(mcp_server.add_tracks_to_playlist(7, [3]))
    removed = json.loads(mcp_server.remove_tracks_from_playlist(7, [3]))
    deleted = json.loads(mcp_server.delete_playlist(7))

    assert created == {"id": 7, "name": "Favourites", "tracks_added": 2}
    assert library.added == (7, [3])
    assert library.removed == (7, [3])
    assert library.deleted == 7
    assert added == {"added": 1}
    assert removed == {"removed": 1}
    assert deleted == {"deleted": 7}
    assert sent == [{"action": "refresh_playlists"}] * 4


def test_playlist_tools_work_when_app_is_not_running(monkeypatch):
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())

    def unavailable(command):
        raise ConnectionRefusedError("Refrain is not running")

    monkeypatch.setattr(mcp_server, "send_command", unavailable)
    assert json.loads(mcp_server.create_playlist("Offline"))["id"] == 7


def test_playlist_refresh_failure_is_logged_but_does_not_fail(monkeypatch, caplog):
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())

    def broken(command):
        raise RuntimeError("socket exploded")

    monkeypatch.setattr(mcp_server, "send_command", broken)
    with caplog.at_level(logging.WARNING, logger="refrain.mcp_server"):
        assert json.loads(mcp_server.create_playlist("Offline"))["id"] == 7
    assert "Could not notify Refrain of playlist changes" in caplog.text


def test_native_announcement_queue_commands(monkeypatch):
    sent = []
    monkeypatch.setattr(mcp_server, "_lib", lambda: FakeLibrary())
    monkeypatch.setattr(mcp_server, "send_command", sent.append)

    queued = json.loads(mcp_server.queue_announcement("Next up", 1))
    cleared_track = json.loads(mcp_server.clear_announcements(1))
    cleared_all = json.loads(mcp_server.clear_announcements())
    invalid = json.loads(mcp_server.queue_announcement("Missing", 999))

    assert queued == {"queued_for_track": 1, "text": "Next up", "one_shot": True}
    assert cleared_track == {"cleared": 1}
    assert cleared_all == {"cleared": "all"}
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
    monkeypatch.setattr(mcp_server, "send_command", sent.append)

    result = json.loads(mcp_server.announce("Use app playback"))

    assert result == {"announced": "Use app playback", "engine": "reverb", "duration_s": 1.25}
    assert sent == [
        {
            "action": "play_announcement",
            "wav": "/tmp/announcement.wav",
            "duration": 1.25,
        }
    ]


def test_mcp_startup_launches_gui_only_when_app_is_absent(monkeypatch):
    launched = []

    class FakePopen:
        def __init__(self, command, **kwargs):
            launched.append(command)

    monkeypatch.setattr(mcp_server.subprocess, "Popen", FakePopen)
    monkeypatch.setenv("APPIMAGE", "/home/user/Applications/Refrain.AppImage")

    checks = {"count": 0}

    def absent_then_running(name):
        checks["count"] += 1
        if checks["count"] == 1:
            raise RuntimeError("no app")
        return "Paused"

    monkeypatch.setattr(mcp_server, "_mpris_get", absent_then_running)
    mcp_server._ensure_app_running()
    assert launched == [["/home/user/Applications/Refrain.AppImage"]]

    launched.clear()
    monkeypatch.setattr(mcp_server, "_mpris_get", lambda name: "Paused")
    mcp_server._ensure_app_running()
    assert launched == []


def test_reverb_setup_reports_missing_configuration(monkeypatch):
    from refrain import tts

    monkeypatch.setattr(tts, "engine_choice", lambda: "auto")
    monkeypatch.setattr(
        tts,
        "reverb_config",
        lambda: {"reference": "", "transcript": "", "language": "en", "variant": "int8"},
    )
    result = json.loads(mcp_server.reverb_setup())
    assert result["configured"] is False
    assert result["reference_set"] is False
    assert result["ready_to_test"] is False
    assert any("Transcript" in step for step in result["steps"])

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
    result = json.loads(mcp_server.reverb_setup())
    assert result["configured"] is True
    assert result["ready_to_test"] is True
    assert result["variant"] == "fp32"


def test_recommended_quality_tiers():
    assert mcp_server._recommended_quality(12) == "fp32"
    assert mcp_server._recommended_quality(11.9) == "fp16"
    assert mcp_server._recommended_quality(8) == "fp16"
    assert mcp_server._recommended_quality(7.9) == "int8"
    assert mcp_server._recommended_quality(0) == "int8"


def test_detect_gpu_reads_amd_from_sysfs(monkeypatch, tmp_path):
    device = tmp_path / "card0" / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x1002\n")
    (device / "mem_info_vram_total").write_text(str(8 * 1024**3))
    monkeypatch.setattr(mcp_server, "_lspci_gpu_name", lambda vendor: "AMD Test GPU")

    assert mcp_server._detect_gpu(tmp_path) == ("AMD Test GPU", 8.0)


def test_detect_gpu_reads_intel_from_sysfs(monkeypatch, tmp_path):
    device = tmp_path / "card1" / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x8086\n")
    monkeypatch.setattr(mcp_server, "_lspci_gpu_name", lambda vendor: "Intel Test GPU")

    assert mcp_server._detect_gpu(tmp_path) == ("Intel Test GPU", 0.0)


def test_reverb_setup_recommends_int8_without_gpu(monkeypatch):
    from refrain import tts

    monkeypatch.setattr(tts, "engine_choice", lambda: "reverb")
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
        "_system_report",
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


def test_playback_control_uses_explicit_actions(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_mpris_call", lambda method: calls.append(method))

    assert json.loads(mcp_server.playback_control(mcp_server.PlaybackAction.PLAY_OR_PAUSE)) == {
        "ok": "play_or_pause"
    }
    assert json.loads(mcp_server.playback_control(mcp_server.PlaybackAction.NEXT_TRACK)) == {
        "ok": "next_track"
    }
    assert calls == ["PlayPause", "Next"]
    with pytest.raises(ValueError):
        mcp_server.PlaybackAction("play")


def test_app_status_checks_mpris_and_control(monkeypatch):
    sent = []
    monkeypatch.setattr(mcp_server, "_mpris_get", lambda name: "Paused")
    monkeypatch.setattr(mcp_server, "send_command", sent.append)

    result = json.loads(mcp_server.app_status())

    assert result == {"running": True, "ready": True, "playback_status": "Paused"}
    assert sent == [{"action": "ping"}]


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

    assert result[0]["plays"] == 3
