"""MCP server: let an AI search the library, build playlists, and control playback.

Run with ``refrain-mcp`` (stdio transport). Library and playlist operations
share Refrain's SQLite database; the running app picks up playlist changes
within a few seconds. Playback control goes through MPRIS D-Bus, so the
desktop app must be running for those tools.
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
        "playback of the running app via MPRIS. Build dynamic playlists by "
        "searching with different queries and collecting track IDs."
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


def _mpris_call(method, *args):
    from gi.repository import Gio

    proxy = Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION,
        Gio.DBusProxyFlags.NONE,
        None,
        "org.mpris.MediaPlayer2.refrain",
        "/org/mpris/MediaPlayer2",
        "org.mpris.MediaPlayer2.Player",
        None,
    )
    return proxy.call_sync(method, Gio.VariantTuple.new(*args) if args else None, 0, 5000, None)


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


@server.tool()
def list_playlists() -> str:
    """List playlists with their names, IDs and track counts."""
    return json.dumps(_lib().playlists())


@server.tool()
def create_playlist(name: str, track_ids: list[int] | None = None) -> str:
    """Create a playlist, optionally adding tracks by ID (see search_tracks).
    The running Refrain app shows it within a few seconds."""
    playlist_id = _lib().create_playlist(name)
    if track_ids:
        _lib().add_to_playlist(playlist_id, track_ids)
    return json.dumps({"id": playlist_id, "name": name, "tracks_added": len(track_ids or [])})


@server.tool()
def add_tracks_to_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Append tracks to an existing playlist."""
    _lib().add_to_playlist(playlist_id, track_ids)
    return json.dumps({"added": len(track_ids)})


@server.tool()
def get_playlist(playlist_id: int) -> str:
    """Return the ordered tracks of a playlist."""
    return json.dumps([_track_dict(t) for t in _lib().playlist_tracks(playlist_id)])


@server.tool()
def delete_playlist(playlist_id: int) -> str:
    """Delete a playlist (does not touch any audio files)."""
    _lib().delete_playlist(playlist_id)
    return json.dumps({"deleted": playlist_id})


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
def announce(text: str) -> str:
    """Speak a short message over the speakers (DJ-style interjection).
    Requires espeak-ng installed on the host. Plays alongside the music."""
    import shutil
    import subprocess
    import tempfile

    engine = shutil.which("espeak-ng") or shutil.which("espeak")
    if engine is None:
        return json.dumps(
            {
                "error": "no TTS engine found",
                "hint": "Install espeak-ng (pacman -S espeak-ng) to enable spoken announcements.",
            }
        )
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav = tmp.name
    subprocess.run([engine, "-w", wav, text[:500]], check=True)
    subprocess.Popen(
        ["mpv", "--no-video", "--ao=pipewire", "--volume=90", wav],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return json.dumps({"announced": text})


def main():
    logging.basicConfig(level=logging.WARNING)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
