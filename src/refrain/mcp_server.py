"""MCP server: let an AI search the library, build playlists, and control playback.

Run with ``refrain-mcp`` (stdio transport). Library and playlist operations
share Refrain's SQLite database and notify the running app through its local
control socket. Playback control goes through MPRIS D-Bus, so the desktop app
must be running for those tools.
"""

import json
import logging

from mcp.server.mcpserver import MCPServer

from .library import Library

log = logging.getLogger(__name__)

server = MCPServer(
    name="refrain",
    instructions=(
        "Control the Refrain music player. Search the local library, create and "
        "edit playlists (the app picks up changes automatically), and control "
        "playback of the running app. Start a playlist with play_playlist "
        "(playback_control play only resumes the current queue). For planned "
        "track-start DJ announcements, use queue_announcement with a track ID; "
        "the app triggers it natively on track start. For an immediate gap "
        "announcement, call wait_for_track_end(lead_time_seconds=5), then "
        "announce. Music ducks automatically. playback_status tells you what "
        "is playing and how long is left."
    ),
)

_library = None


def _lib():
    global _library
    if _library is None:
        _library = Library()
    return _library


def _track_dict(track):
    return {
        "id": track.id,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "genre": track.genre,
        "year": track.year,
        "duration": track.duration,
        "path": track.path,
    }


def _mpris_proxy():
    from gi.repository import Gio

    return Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION,
        Gio.DBusProxyFlags.NONE,
        None,
        "org.mpris.MediaPlayer2.refrain",
        "/org/mpris/MediaPlayer2",
        "org.mpris.MediaPlayer2.Player",
        None,
    )


def _mpris_call(method, *args):
    from gi.repository import GLib

    proxy = _mpris_proxy()
    params = GLib.Variant("(s)", args) if args else None
    return proxy.call_sync(method, params, 0, 5000, None)


def _mpris_get(name):
    from gi.repository import GLib

    proxy = _mpris_proxy()
    result = proxy.call_sync(
        "org.freedesktop.DBus.Properties.Get",
        GLib.Variant("(ss)", ("org.mpris.MediaPlayer2.Player", name)),
        0,
        5000,
        None,
    )
    return result.get_child_value(0).get_variant().unpack()


def _mpris_set(name, type_string, value):
    from gi.repository import GLib

    proxy = _mpris_proxy()
    proxy.call_sync(
        "org.freedesktop.DBus.Properties.Set",
        GLib.Variant(
            "(ssv)", ("org.mpris.MediaPlayer2.Player", name, GLib.Variant(type_string, value))
        ),
        0,
        5000,
        None,
    )


# ---------------------------------------------------------------------- library


@server.tool()
def search_tracks(query: str = "", limit: int = 50) -> str:
    """Search tracks by title, artist, album or genre. Empty query lists all.
    Returns JSON with track IDs for use with the playlist tools."""
    tracks = _lib().tracks(query)[: max(1, min(limit, 500))]
    return json.dumps([_track_dict(t) for t in tracks])


@server.tool()
def library_stats() -> str:
    """Return total track count and distinct artists/albums in the library."""
    tracks = _lib().tracks()
    return json.dumps(
        {
            "tracks": len(tracks),
            "artists": len({t.artist for t in tracks}),
            "albums": len({t.album for t in tracks}),
        }
    )


# ---------------------------------------------------------------------- playlists


def _notify_playlists_changed():
    """Refresh the running app immediately; do nothing if it is not running."""
    from .control import send_command

    try:
        send_command({"action": "refresh_playlists"})
    except OSError as exc:
        log.debug("Could not notify Refrain of playlist changes: %s", exc)


@server.tool()
def list_playlists() -> str:
    """List playlists with their names, IDs and track counts."""
    return json.dumps(_lib().playlists())


@server.tool()
def create_playlist(name: str, track_ids: list[int] | None = None) -> str:
    """Create a playlist, optionally adding tracks by ID (see search_tracks).
    The running Refrain app refreshes immediately."""
    playlist_id = _lib().create_playlist(name)
    if track_ids:
        _lib().add_to_playlist(playlist_id, track_ids)
    _notify_playlists_changed()
    return json.dumps({"id": playlist_id, "name": name, "tracks_added": len(track_ids or [])})


@server.tool()
def add_tracks_to_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Append tracks to an existing playlist."""
    _lib().add_to_playlist(playlist_id, track_ids)
    _notify_playlists_changed()
    return json.dumps({"added": len(track_ids)})


@server.tool()
def get_playlist(playlist_id: int) -> str:
    """Return the ordered tracks of a playlist."""
    return json.dumps([_track_dict(t) for t in _lib().playlist_tracks(playlist_id)])


@server.tool()
def delete_playlist(playlist_id: int) -> str:
    """Delete a playlist (does not touch any audio files)."""
    _lib().delete_playlist(playlist_id)
    _notify_playlists_changed()
    return json.dumps({"deleted": playlist_id})


@server.tool()
def top_tracks(limit: int = 25) -> str:
    """Most-played tracks with play counts and last-played timestamps.
    Great for building playlists around the user's proven favorites."""
    rows = _lib().top_tracks(limit)
    return json.dumps(
        [
            dict(
                _track_dict(row["track"]),
                play_count=row["play_count"],
                last_played=row["last_played"],
            )
            for row in rows
        ]
    )


@server.tool()
def play_history(limit: int = 50) -> str:
    """Most recent qualified listens (half the track or 4 minutes), newest first."""
    rows = _lib().recent_plays(limit)
    return json.dumps([dict(_track_dict(row["track"]), played_at=row["played_at"]) for row in rows])


# ---------------------------------------------------------------------- playback


@server.tool()
def playback_control(action: str) -> str:
    """Control the running app. action: play, pause, play_pause, next, previous, stop."""
    methods = {
        "play": "Play",
        "pause": "Pause",
        "play_pause": "PlayPause",
        "next": "Next",
        "previous": "Previous",
        "stop": "Stop",
    }
    if action not in methods:
        return json.dumps({"error": f"unknown action {action!r}", "valid": list(methods)})
    try:
        _mpris_call(methods[action])
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"ok": action})


@server.tool()
def play_file(path: str) -> str:
    """Play a specific local audio file in the running app (by absolute path)."""
    from pathlib import Path

    try:
        _mpris_call("OpenUri", Path(path).as_uri())
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"playing": path})


@server.tool()
def announce(text: str, duck: bool = True) -> str:
    """Speak a short message over the speakers (DJ-style interjection).
    Uses the configured voice (Reverb clone, Piper fallback). The music
    volume is ducked under the announcement and restored afterwards."""
    import threading

    from .tts import play_wav, synthesize_announcement

    try:
        engine, wav, duration = synthesize_announcement(text)
    except Exception as exc:
        return json.dumps({"error": str(exc)})

    original_volume = None
    if duck:
        try:
            original_volume = _mpris_get("Volume")
            _mpris_set("Volume", "d", min(original_volume, 0.25))
        except Exception:
            original_volume = None
    play_wav(wav)

    if original_volume is not None:

        def restore():
            try:
                _mpris_set("Volume", "d", original_volume)
            except Exception as exc:
                log.warning("Could not restore volume: %s", exc)

        threading.Timer(duration + 0.5, restore).start()
    return json.dumps({"announced": text, "engine": engine, "duration_s": duration})


@server.tool()
def queue_announcement(text: str, track_id: int, duck: bool = True) -> str:
    """Queue a one-shot announcement for the next time a library track starts.
    Multiple announcements for one track play in order. The announcement is
    consumed when that track starts; queue it again to replay it. Use
    search_tracks to find track IDs and clear_announcements to cancel."""
    if not text.strip():
        return json.dumps({"error": "Announcement text cannot be empty"})
    if _lib().get(track_id) is None:
        return json.dumps({"error": f"Unknown track ID: {track_id}"})
    from .control import send_command

    try:
        send_command(
            {"action": "queue_announcement", "text": text, "track_id": track_id, "duck": duck}
        )
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"queued_for_track": track_id, "text": text, "one_shot": True})


@server.tool()
def clear_announcements(track_id: int | None = None) -> str:
    """Clear waiting announcements for one track, or all tracks when omitted.
    Does not interrupt an announcement already playing."""
    from .control import send_command

    try:
        send_command({"action": "clear_announcements", "track_id": track_id})
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"cleared": track_id if track_id is not None else "all"})


@server.tool()
def playback_status() -> str:
    """Current track, playback state, position and remaining seconds.
    Use this to judge when to make an announcement."""
    try:
        metadata = _mpris_get("Metadata")
        position = _mpris_get("Position") / 1_000_000
        status = _mpris_get("PlaybackStatus")
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    duration = metadata.get("mpris:length", 0) / 1_000_000
    return json.dumps(
        {
            "status": status,
            "title": metadata.get("xesam:title", ""),
            "artist": ", ".join(metadata.get("xesam:artist", [])),
            "album": metadata.get("xesam:album", ""),
            "position_s": position,
            "duration_s": duration,
            "remaining_s": max(0.0, duration - position),
        }
    )


@server.tool()
def wait_for_track_end(timeout_seconds: int = 600, lead_time_seconds: float = 3.0) -> str:
    """Block until the current track is about to end (remaining <= lead_time),
    then return playback_status. Ideal before a DJ announcement: call this,
    then announce, so the snippet lands in the gap between songs.
    Returns early if the track changes or playback stops."""
    import time

    deadline = time.monotonic() + min(timeout_seconds, 3600)
    while time.monotonic() < deadline:
        try:
            metadata = _mpris_get("Metadata")
            position = _mpris_get("Position") / 1_000_000
            status = _mpris_get("PlaybackStatus")
        except Exception as exc:
            return json.dumps({"error": str(exc)})
        duration = metadata.get("mpris:length", 0) / 1_000_000
        remaining = duration - position
        if status != "Playing" or remaining <= lead_time_seconds:
            return playback_status()
        time.sleep(min(0.5, max(0.1, remaining - lead_time_seconds)))
    return json.dumps({"timeout": True})


@server.tool()
def play_playlist(playlist_id: int, shuffle: bool = False) -> str:
    """Start playing a playlist in the running app, replacing the queue.
    This (not playback_control play) is how you start a playlist you built."""
    from .control import send_command

    try:
        send_command({"action": "play_playlist", "playlist_id": playlist_id})
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    if shuffle:
        try:
            _mpris_set("Shuffle", "b", True)
        except Exception as exc:
            log.warning("Could not enable shuffle: %s", exc)
    return json.dumps({"playing_playlist": playlist_id})


@server.tool()
def play_tracks(track_ids: list[int]) -> str:
    """Play an arbitrary ordered list of track IDs as the queue, without
    needing to create a playlist first."""
    from .control import send_command

    try:
        send_command({"action": "play_tracks", "track_ids": track_ids})
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"queued": len(track_ids)})


def main():
    logging.basicConfig(level=logging.WARNING)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
