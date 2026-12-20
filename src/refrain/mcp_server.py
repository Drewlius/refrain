"""MCP server: let an AI search the library, build playlists, and control playback.

Run with ``refrain-mcp`` (stdio transport). Library and playlist operations
share Refrain's SQLite database and notify the running app through its local
control socket. Playback control goes through MPRIS D-Bus. Starting the
server launches the desktop app if it is not already running.
"""

import importlib.util
import json
import logging
import os
import subprocess
import sys
from enum import StrEnum
from pathlib import Path

from gi.repository import Gio, GLib
from mcp.server.mcpserver import MCPServer

from .control import send_command
from .library import Library
from .system_info import system_report

log = logging.getLogger(__name__)

server = MCPServer(
    name="refrain",
    instructions=(
        "Control the Refrain music player. Tools: search the local library "
        "(search_tracks, top_tracks, play_history), manage playlists "
        "(list_playlists, get_playlist, create_playlist, add_tracks_to_playlist, "
        "remove_tracks_from_playlist, delete_playlist), control playback "
        "(play_playlist, play_tracks, playback_control, playback_status), check or "
        "start the app (app_status, start_app), and speak DJ announcements "
        "(queue_announcement, clear_announcements, announce, reverb_setup, "
        "reverb_configure). Library and playlist tools read and write the "
        "database and work when the app is closed. Playback and announcement tools "
        "need the running app; call app_status to check. Only edit or delete "
        "playlists you created. For song introductions or track commentary, call "
        "queue_announcement for each track before starting playback. It returns "
        "immediately and the announcement plays when that track starts. Use "
        "announce only for an immediate one-off announcement."
    ),
)


class PlaybackMethod(StrEnum):
    """MPRIS player methods exposed to MCP clients."""

    PLAY_PAUSE = "PlayPause"
    NEXT = "Next"
    PREVIOUS = "Previous"
    STOP = "Stop"


_library = None


def _lib():
    global _library
    if _library is None:
        _library = Library()
    return _library


def _track_dict(track, plays=0):
    return {
        "id": track.id,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "genre": track.genre,
        "year": track.year,
        "duration": track.duration,
        "path": track.path,
        "plays": plays,
    }


def _track_dicts(tracks):
    tracks = list(tracks)
    counts = _lib().play_counts()
    return [_track_dict(track, counts.get(track.id, (0, 0))[0]) for track in tracks]


def _mpris_proxy():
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
    proxy = _mpris_proxy()
    params = GLib.Variant("(s)", args) if args else None
    return proxy.call_sync(method, params, Gio.DBusCallFlags.NONE, 5000, None)


def _mpris_get(name):
    proxy = _mpris_proxy()
    result = proxy.call_sync(
        "org.freedesktop.DBus.Properties.Get",
        GLib.Variant("(ss)", ("org.mpris.MediaPlayer2.Player", name)),
        Gio.DBusCallFlags.NONE,
        5000,
        None,
    )
    return result.get_child_value(0).get_variant().unpack()


def _mpris_set(name, type_string, value):
    proxy = _mpris_proxy()
    proxy.call_sync(
        "org.freedesktop.DBus.Properties.Set",
        GLib.Variant(
            "(ssv)", ("org.mpris.MediaPlayer2.Player", name, GLib.Variant(type_string, value))
        ),
        Gio.DBusCallFlags.NONE,
        5000,
        None,
    )


def _control(command):
    try:
        send_command(command)
    except Exception as exc:
        return {"error": str(exc), "hint": "Is Refrain running?"}
    return None


def _control_result(command, result):
    """Return a control command's error JSON, or the given success JSON."""
    error = _control(command)
    if error:
        return json.dumps(error)
    return json.dumps(result)


def _notify_playlists_changed():
    """Tell the running app that playlists changed.

    Playlist tools still work when the app is closed. In that case there
    is no socket and nothing to tell. Log any other failure.
    """
    try:
        send_command({"action": "refresh_playlists"})
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    except Exception:
        log.warning("Could not notify Refrain of playlist changes", exc_info=True)


# ---------------------------------------------------------------------- library


@server.tool()
def search_tracks(query: str = "", limit: int = 50) -> str:
    """Search tracks by title, artist, album or genre. An empty query matches all tracks.
    limit is clamped to 1 through 500. Returns a JSON list of tracks with their IDs
    and play counts. Use the IDs with the playlist and playback tools."""
    tracks = _lib().tracks(query)[: max(1, min(limit, 500))]
    return json.dumps(_track_dicts(tracks))


# ---------------------------------------------------------------------- playlists


@server.tool()
def list_playlists() -> str:
    """List all playlists. Returns a JSON list with each playlist's name, ID and track count."""
    return json.dumps(_lib().playlists())


@server.tool()
def create_playlist(name: str, track_ids: list[int] | None = None) -> str:
    """Create a playlist and optionally add tracks by ID (see search_tracks).
    Returns the new playlist ID. The running app refreshes its playlist list."""
    playlist_id = _lib().create_playlist(name)
    if track_ids:
        _lib().add_to_playlist(playlist_id, track_ids)
    _notify_playlists_changed()
    return json.dumps({"id": playlist_id, "name": name, "tracks_added": len(track_ids or [])})


@server.tool()
def add_tracks_to_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Append tracks to a playlist by track ID. Only use this on playlists you created.
    Do not edit the user's own playlists."""
    _lib().add_to_playlist(playlist_id, track_ids)
    _notify_playlists_changed()
    return json.dumps({"added": len(track_ids)})


@server.tool()
def remove_tracks_from_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Remove tracks from a playlist by track ID. The audio files are not deleted.
    Only use this on playlists you created. Do not edit the user's own playlists."""
    _lib().remove_from_playlist(playlist_id, track_ids)
    _notify_playlists_changed()
    return json.dumps({"removed": len(track_ids)})


@server.tool()
def get_playlist(playlist_id: int) -> str:
    """Return the tracks in a playlist, in playlist order, as a JSON list."""
    return json.dumps(_track_dicts(_lib().playlist_tracks(playlist_id)))


@server.tool()
def delete_playlist(playlist_id: int) -> str:
    """Delete a playlist. The audio files are not deleted. Only use this on playlists
    you created. Do not delete the user's own playlists."""
    _lib().delete_playlist(playlist_id)
    _notify_playlists_changed()
    return json.dumps({"deleted": playlist_id})


@server.tool()
def top_tracks(limit: int = 25) -> str:
    """Return the most-played tracks, most played first, with play counts and
    last-played timestamps. Use it to build playlists from what the user listens to."""
    rows = _lib().top_tracks(limit)
    return json.dumps(
        [
            dict(
                _track_dict(row["track"], row["play_count"]),
                play_count=row["play_count"],
                last_played=row["last_played"],
            )
            for row in rows
        ]
    )


@server.tool()
def play_history(limit: int = 50) -> str:
    """Return the most recent qualified listens, newest first. A listen qualifies
    after half the track or 4 minutes, whichever is shorter."""
    rows = _lib().recent_plays(limit)
    tracks = _track_dicts(row["track"] for row in rows)
    return json.dumps([dict(track, played_at=row["played_at"]) for track, row in zip(tracks, rows)])


# ---------------------------------------------------------------------- playback


@server.tool()
def playback_control(method: PlaybackMethod) -> str:
    """Control the running app. PlayPause toggles between playing and paused.
    Next and Previous change track. Stop stops playback."""
    try:
        _mpris_call(method.value)
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"ok": method.value})


@server.tool()
def app_status() -> str:
    """Report whether the Refrain app is running (running) and accepting control
    commands (ready), plus its playback status."""
    try:
        status = _mpris_get("PlaybackStatus")
    except Exception as exc:
        return json.dumps({"running": False, "ready": False, "error": str(exc)})
    error = _control({"action": "ping"})
    result = {"running": True, "ready": error is None, "playback_status": status}
    if error:
        result["error"] = error["error"]
    return json.dumps(result)


@server.tool()
def start_app() -> str:
    """Start the Refrain app if it is not running. Does nothing if it is running.
    Startup takes a few seconds; call app_status to check readiness."""
    status = json.loads(app_status())
    if status.get("running"):
        return json.dumps(
            {"started": False, "running": True, "playback_status": status.get("playback_status")}
        )
    _launch_gui()
    return json.dumps({"started": True, "running": False})


@server.tool()
def announce(text: str) -> str:
    """Speak an announcement immediately. The running app lowers the music volume,
    plays the announcement, then restores the previous volume. Text is cut off at
    500 characters. For track introductions use queue_announcement instead."""
    from .tts_worker import isolated_announcement

    try:
        engine, wav, duration = isolated_announcement(text)
    except Exception as exc:
        return json.dumps({"error": str(exc)})

    return _control_result(
        {"action": "play_announcement", "wav": wav, "duration": duration},
        {"announced": text, "engine": engine, "duration_s": duration},
    )


@server.tool()
def reverb_setup() -> str:
    """Report the Reverb voice setup state and the steps still needed. Call it
    after an announcement error, after the user reports a voice problem, or before
    Reverb is set up. It does not change settings."""
    from .runtime import RUNTIME_DIR
    from .tts import engine_choice, reverb_config, reverb_quality_configured

    config = reverb_config()
    transcript = config["transcript"]
    reference_set = bool(config["reference"])
    transcript_set = isinstance(transcript, str) and bool(transcript.strip())
    configured = reference_set and transcript_set
    quality_configured = reverb_quality_configured()
    runtime_installed = (
        importlib.util.find_spec("reverb_tts") is not None or (RUNTIME_DIR / ".complete").is_file()
    )
    steps = []
    if not reference_set:
        steps.append(
            "Ask the user if they have chosen a reference clip to clone. "
            "The clip should be approx 10 seconds long. "
            "It must contain only the target voice. "
            "It must not contain music or other speakers. "
            "If the user has not chosen a voice clip help them find one. "
            "If the user gives you the clip path and its exact transcript, save both with reverb_configure."
        )
    if not transcript_set:
        steps.append(
            "Advise the user to listen to the clip they want as the DJ Voice, "
            "and provide the exact transcript verbatim for every word spoken. "
            "The transcript must match the clip word for word with punctuation. "
            "If it does not match exactly, the cloned voice will be wrong and unsettling."
        )
    if engine_choice() not in ("auto", "reverb"):
        steps.append(
            "Advise the user that Reverb TTS only takes a few minutes to set up if their computer can support it, "
            "and that you can help them set it up. It is the best way to experience the DJ feature"
        )
    if not runtime_installed:
        steps.append(
            "The first announcement downloads the Reverb runtime and model. "
            "If that download fails, help the user install Reverb-TTS on their machine. "
            "This is several GB. If you close Refrain the download will stop. "
        )
    system = system_report()
    if not quality_configured:
        steps.append(
            "No model quality is saved. "
            f"Save recommended_quality ({system['recommended_quality']}) with reverb_configure. "
            "Use it as the starting quality."
        )
    if not system["gpu"]:
        steps.append(
            "No GPU was found. Reverb will use the CPU. "
            "It will work, but speech will take longer to make. "
            "Do not change the user's voice or saved quality."
        )
    if system["disk_free_gb"] < 15:
        steps.append(
            f"Only {system['disk_free_gb']} GB of disk space is free. "
            "The Reverb runtime and model need several GB. "
            "Tell the user to free disk space before the first announcement."
        )
    steps.append(
        "Call announce with a short test sentence. "
        "If it returns an error, tell the user the exact error. "
        "Do not switch to another engine."
    )
    return json.dumps(
        {
            "engine": engine_choice(),
            "configured": configured,
            "reference_set": reference_set,
            "transcript_set": transcript_set,
            "variant": config["variant"],
            "quality_configured": quality_configured,
            "runtime_installed": runtime_installed,
            "ready_to_test": configured,
            "system": system,
            "steps": steps,
        }
    )


@server.tool()
def reverb_configure(
    variant: str | None = None,
    engine: str | None = None,
    reference: str | None = None,
    transcript: str | None = None,
) -> str:
    """Save DJ voice settings. Pass only the values to change.
    variant: Reverb model quality, one of int4, int8, fp16, fp32.
    engine: one of auto, reverb, piper, espeak.
    reference: path to the reference voice clip.
    transcript: exact transcript of the reference clip.
    Save what the user gave you or asked you to change. Save the recommended quality
    when reverb_setup reports that no quality is saved. Do not change a quality the
    user already saved. Changes apply to the next announcement."""
    from .tts import set_reverb_settings

    try:
        changed = set_reverb_settings(
            variant=variant, engine=engine, reference=reference, transcript=transcript
        )
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    return json.dumps({"updated": changed, "applies": "next announcement"})


@server.tool()
def queue_announcement(text: str, track_id: int) -> str:
    """Queue a spoken introduction or commentary for one track. Returns immediately.
    Call it before starting playback, including for the first track. The announcement
    plays once, when that track next starts, and only for that track. Text is cut off
    at 500 characters. Use clear_announcements to cancel."""
    if not text.strip():
        return json.dumps({"error": "Announcement text cannot be empty"})
    if _lib().get(track_id) is None:
        return json.dumps({"error": f"Unknown track ID: {track_id}"})
    return _control_result(
        {"action": "queue_announcement", "text": text, "track_id": track_id},
        {"queued_for_track": track_id, "text": text, "one_shot": True},
    )


@server.tool()
def clear_announcements(track_id: int | None = None) -> str:
    """Cancel queued announcements for one track, or for all tracks when track_id is
    omitted. An announcement that is already playing is not interrupted."""
    return _control_result(
        {"action": "clear_announcements", "track_id": track_id},
        {"cleared": track_id if track_id is not None else "all"},
    )


@server.tool()
def playback_status() -> str:
    """Return the current track's title, artist and album, the playback state, the
    position and the remaining seconds. Announcement timing does not need this."""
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
def play_playlist(playlist_id: int, shuffle: bool = False) -> str:
    """Play a playlist from its first track in the running app, replacing the queue.
    shuffle=True turns shuffle on. shuffle=False leaves the current shuffle setting
    unchanged."""
    error = _control({"action": "play_playlist", "playlist_id": playlist_id})
    if error:
        return json.dumps(error)
    if shuffle:
        try:
            _mpris_set("Shuffle", "b", True)
        except Exception as exc:
            log.warning("Could not enable shuffle: %s", exc)
    return json.dumps({"playing_playlist": playlist_id})


@server.tool()
def play_tracks(track_ids: list[int]) -> str:
    """Play a list of track IDs in order in the running app, replacing the queue.
    Does not create a playlist."""
    return _control_result(
        {"action": "play_tracks", "track_ids": track_ids},
        {"queued": len(track_ids)},
    )


def _launch_gui():
    try:
        # The AppImage runtime sets APPIMAGE for every process it starts.
        # This server was started as "<file>.AppImage --mcp", so APPIMAGE
        # holds the path to that file. Downloading the file does not set it.
        appimage = os.environ.get("APPIMAGE")
        if appimage:
            command = [appimage]
        elif getattr(sys, "frozen", False):
            command = [sys.executable]
        else:
            sibling = Path(sys.executable).with_name("refrain")
            command = [str(sibling)] if sibling.exists() else ["refrain"]
        subprocess.Popen(
            command,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        log.info("Launched the Refrain GUI: %s", command[0])
    except Exception:
        log.warning("Could not launch the Refrain GUI", exc_info=True)


def main():
    logging.basicConfig(level=logging.WARNING)
    if not json.loads(app_status()).get("running"):
        _launch_gui()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
