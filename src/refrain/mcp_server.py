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
from contextlib import ExitStack
from enum import StrEnum
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .control import send_command
from .library import Library
from .system_info import system_report

log = logging.getLogger(__name__)

server = MCPServer(
    name="refrain",
    instructions=(
        "Control the Refrain music player. "
        "Search the library. Make and edit playlists. Control playback. "
        "Use app_status to check that the app is ready. "
        "Use play_playlist to start a playlist. "
        "Use play_tracks to start tracks. "
        "Use playback_control to pause, resume, move to the next or previous track, or stop playback. "
        "Use queue_announcement to put a DJ announcement between songs. Queue one for each track before starting playback. The call returns after the announcements are queued. "
        "Use announce to speak now. "
        "You cannot hear audio. Do not guess how an announcement sounded. "
        "If an announcement tool returns an error, tell the user the exact error. "
        "If the user says an announcement is wrong, call reverb_setup. "
        "The voice the user chose for Reverb is the best option. Do not replace it. "
        "If the user gives you a reference clip and its exact transcript, save both with reverb_configure. "
        "If no model quality is saved, save the recommended_quality from reverb_setup as the starting quality. "
        "If the user already saved a model quality, do not change it."
    ),
)


class PlaybackAction(StrEnum):
    """Playback actions exposed to MCP clients. These are not MPRIS method
    names. ``playback_control`` maps each action to the MPRIS method that
    implements it."""

    PLAY_OR_PAUSE = "play_or_pause"
    NEXT_TRACK = "next_track"
    PREVIOUS_TRACK = "previous_track"
    STOP_TRACK = "stop_track"


_MPRIS_METHOD_BY_ACTION = {
    PlaybackAction.PLAY_OR_PAUSE: "PlayPause",
    PlaybackAction.NEXT_TRACK: "Next",
    PlaybackAction.PREVIOUS_TRACK: "Previous",
    PlaybackAction.STOP_TRACK: "Stop",
}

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
    """Search tracks by title, artist, album, or genre.
    An empty query returns tracks up to the limit.
    The result includes track IDs for the playlist tools."""
    tracks = _lib().tracks(query)[: max(1, min(limit, 500))]
    return json.dumps(_track_dicts(tracks))


# ---------------------------------------------------------------------- playlists


@server.tool()
def list_playlists() -> str:
    """List playlists with their names, IDs and track counts."""
    return json.dumps(_lib().playlists())


@server.tool()
def create_playlist(name: str, track_ids: list[int] | None = None) -> str:
    """Create a playlist. You may also give track IDs to add to it.
    Use search_tracks to find track IDs.
    If the app is running, its playlist view updates right away."""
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
def remove_tracks_from_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Remove tracks from a playlist without deleting audio files."""
    _lib().remove_from_playlist(playlist_id, track_ids)
    _notify_playlists_changed()
    return json.dumps({"removed": len(track_ids)})


@server.tool()
def get_playlist(playlist_id: int) -> str:
    """Return the ordered tracks of a playlist."""
    return json.dumps(_track_dicts(_lib().playlist_tracks(playlist_id)))


@server.tool()
def delete_playlist(playlist_id: int) -> str:
    """Delete a playlist (does not touch any audio files)."""
    _lib().delete_playlist(playlist_id)
    _notify_playlists_changed()
    return json.dumps({"deleted": playlist_id})


@server.tool()
def top_tracks(limit: int = 25) -> str:
    """List the tracks the user plays most, with play counts and last played times."""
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
    """List recent listens, newest first.
    A listen counts after half the track or 4 minutes, whichever comes first."""
    rows = _lib().recent_plays(limit)
    tracks = _track_dicts(row["track"] for row in rows)
    return json.dumps([dict(track, played_at=row["played_at"]) for track, row in zip(tracks, rows)])


# ---------------------------------------------------------------------- playback


@server.tool()
def playback_control(action: PlaybackAction) -> str:
    """Control playback. Pass one PlaybackAction value."""
    try:
        _mpris_call(_MPRIS_METHOD_BY_ACTION[action])
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"ok": action.value})


@server.tool()
def app_status() -> str:
    """Check whether Refrain is running and can accept control commands."""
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
def announce(text: str) -> str:
    """Speak the text now. Refrain lowers the music, plays the speech, then restores the music volume."""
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
    """Report the Reverb setup state and the next steps.

    Call this after an announcement error, after the user reports a
    problem, or before Reverb is set up. This tool does not change settings."""
    from .runtime import RUNTIME_DIR
    from .tts import engine_choice, reverb_config, reverb_quality_configured

    config = reverb_config()
    reference_set = bool(config["reference"])
    transcript_set = bool(config["transcript"].strip())
    configured = reference_set and transcript_set
    quality_configured = reverb_quality_configured()
    runtime_installed = (
        importlib.util.find_spec("reverb_tts") is not None or (RUNTIME_DIR / ".complete").is_file()
    )
    steps = []
    if not reference_set:
        steps.append(
            "Ask the user to choose a reference clip. "
            "The clip must be 3 to 10 seconds long. "
            "It must contain only the target voice. "
            "It must not contain music or other speakers. "
            "The user chooses the voice. "
            "If the user gives you the clip path and its exact transcript, save both with reverb_configure."
        )
    if not transcript_set:
        steps.append(
            "The transcript must match the clip word for word. "
            "If it does not match, the cloned voice will sound wrong."
        )
    if engine_choice() not in ("auto", "reverb"):
        steps.append("Save the engine value as `reverb` with reverb_configure.")
    if not runtime_installed:
        steps.append(
            "The first announcement downloads the Reverb runtime and model. "
            "This is several GB. "
            "Ask the user to keep Refrain open until the download finishes. "
            "Closing Refrain stops the download."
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
    """Save DJ voice settings.

    Give only the values to change.
    Use this to save what the user gave you or asked you to change.
    Use this to save the starting quality when reverb_setup says no quality is saved.
    Do not change a quality the user already saved.
    Quality must be int4, int8, fp16, or fp32.
    Changes apply to the next announcement."""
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
    """Queue a DJ announcement for a track.

    Refrain plays it between the previous song and this track. For the
    first track, it plays before the track starts. Queue one for each
    track before starting playback. The call returns after the
    announcement is queued. Each announcement plays once.
    Use clear_announcements to cancel it."""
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
    """Cancel waiting announcements. Give a track ID to cancel only that track.
    This does not stop an announcement that is already playing."""
    return _control_result(
        {"action": "clear_announcements", "track_id": track_id},
        {"cleared": track_id if track_id is not None else "all"},
    )


@server.tool()
def playback_status() -> str:
    """Return the current track, playback state, position, and time left."""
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
    """Start a playlist. This replaces the current queue."""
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
    """Play these tracks in order. This replaces the current queue."""
    return _control_result(
        {"action": "play_tracks", "track_ids": track_ids},
        {"queued": len(track_ids)},
    )


def _ensure_app_running():
    """Start the Refrain GUI if it is not running.

    A client may start several MCP servers at once. A file lock lets only
    the first server start the GUI. It waits until the GUI answers on
    D-Bus. The other servers then see that the GUI is running.
    """
    import fcntl
    import time

    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
    with ExitStack() as stack:
        try:
            lock = stack.enter_context(open(runtime / "refrain-gui-launch.lock", "w"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        except Exception:
            log.debug("GUI launch lock unavailable", exc_info=True)
        try:
            _mpris_get("PlaybackStatus")
            return
        except Exception:
            log.debug("Refrain GUI is not running yet", exc_info=True)
        _launch_gui()
        for _ in range(20):
            try:
                _mpris_get("PlaybackStatus")
                return
            except Exception:
                time.sleep(0.5)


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
    _ensure_app_running()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
