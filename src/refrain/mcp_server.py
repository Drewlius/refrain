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
import sqlite3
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
        "Control the Refrain music player. Search the local library, create and "
        "edit playlists (the app picks up changes automatically), and control "
        "playback of the running app. Use app_status to check app readiness. "
        "Start playlists with play_playlist or tracks with play_tracks. Use "
        "playback_control with PlayPause to toggle playback. For song introductions or track "
        "commentary, use queue_announcement before playback; it is non-blocking "
        "and fires at track start. Use announce for an immediate interruption."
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
        response = json.loads(send_command(command))
        if not isinstance(response, dict):
            raise TypeError("Invalid reply from Refrain")
        return response
    except Exception as exc:
        return {"error": str(exc), "hint": "Is Refrain running?"}


def _control_result(command, result):
    response = _control(command)
    return json.dumps(response if "error" in response else result)


def _mutation_result(count_field, count, track_ids, skipped_reason):
    result = {count_field: count}
    if count < len(track_ids):
        result["warning"] = f"Skipped {len(track_ids) - count} {skipped_reason}"
    return result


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
def search_tracks(query: str = "", limit: int = 50, offset: int = 0, compact: bool = False) -> str:
    """Search by title, artist, album or genre. Compact results omit paths and extended metadata."""
    tracks = _lib().tracks(query)
    offset = max(0, offset)
    page = tracks[offset : offset + max(1, min(limit, 500))]
    if compact:
        results = [
            {"id": track.id, "title": track.title, "artist": track.artist, "album": track.album}
            for track in page
        ]
    else:
        results = _track_dicts(page)
    return json.dumps({"tracks": results, "total": len(tracks), "offset": offset})


@server.tool()
def list_playlists() -> str:
    """List playlists with names, IDs, track counts and MCP ownership."""
    return json.dumps(_lib().playlists(include_ownership=True))


@server.tool()
def create_playlist(name: str, track_ids: list[int] | None = None) -> str:
    """Create an MCP-owned playlist and optionally add tracks by ID."""
    track_ids = track_ids or []
    try:
        playlist_id, added = _lib().create_playlist(name, track_ids, owned_by_mcp=True)
    except (ValueError, OverflowError, sqlite3.Error) as exc:
        return json.dumps({"error": str(exc)})
    _notify_playlists_changed()
    return json.dumps(
        {
            "id": playlist_id,
            "name": name.strip(),
            **_mutation_result("tracks_added", added, track_ids, "duplicate track IDs"),
        }
    )


@server.tool()
def add_tracks_to_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Append tracks to an MCP-owned playlist."""
    try:
        added = _lib().add_to_playlist(playlist_id, track_ids, require_mcp_owner=True)
    except (ValueError, OverflowError, sqlite3.Error) as exc:
        return json.dumps({"error": str(exc)})
    _notify_playlists_changed()
    return json.dumps(
        _mutation_result("added", added, track_ids, "duplicate or already present track IDs")
    )


@server.tool()
def remove_tracks_from_playlist(playlist_id: int, track_ids: list[int]) -> str:
    """Remove entries from an MCP-owned playlist while keeping the audio files."""
    try:
        removed = _lib().remove_from_playlist(playlist_id, track_ids, require_mcp_owner=True)
    except (ValueError, OverflowError, sqlite3.Error) as exc:
        return json.dumps({"error": str(exc)})
    _notify_playlists_changed()
    return json.dumps(
        _mutation_result("removed", removed, track_ids, "duplicate or absent playlist entries")
    )


@server.tool()
def get_playlist(playlist_id: int) -> str:
    """Return the tracks in a playlist."""
    return json.dumps(_track_dicts(_lib().playlist_tracks(playlist_id)))


@server.tool()
def delete_playlist(playlist_id: int) -> str:
    """Delete an MCP-owned playlist."""
    try:
        deleted = _lib().delete_playlist(playlist_id, require_mcp_owner=True)
    except (ValueError, OverflowError, sqlite3.Error) as exc:
        return json.dumps({"deleted": False, "error": str(exc)})
    _notify_playlists_changed()
    return json.dumps({"deleted": deleted, "playlist_id": playlist_id})


@server.tool()
def top_tracks(limit: int = 25) -> str:
    """Most-played tracks with play counts and last-played timestamps.
    The plays and play_count fields are aliases retained for compatibility."""
    rows = _lib().top_tracks(max(1, min(limit, 500)))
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
    """Most recent qualified listens (half the track or 4 minutes), newest first."""
    rows = _lib().recent_plays(max(1, min(limit, 500)))
    tracks = _track_dicts(row["track"] for row in rows)
    return json.dumps([dict(track, played_at=row["played_at"]) for track, row in zip(tracks, rows)])


# ---------------------------------------------------------------------- playback


@server.tool()
def playback_control(method: PlaybackMethod) -> str:
    """Methods: PlayPause, Next, Previous, Stop."""
    try:
        _mpris_call(method.value)
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"ok": method.value})


@server.tool()
def app_status() -> str:
    """Check whether Refrain is running and ready for control commands."""
    try:
        status = _mpris_get("PlaybackStatus")
    except Exception as exc:
        return json.dumps({"running": False, "ready": False, "error": str(exc)})
    response = _control({"action": "ping"})
    result = {"running": True, "ready": "error" not in response, "playback_status": status}
    if "error" in response:
        result["error"] = response["error"]
    return json.dumps(result)


@server.tool()
def start_app() -> str:
    """Start the Refrain GUI if it is not already running."""
    status = json.loads(app_status())
    if status.get("running"):
        return json.dumps(
            {"started": False, "running": True, "playback_status": status.get("playback_status")}
        )
    error = _launch_gui()
    return json.dumps({"error": error} if error else {"state": "starting"})


@server.tool()
def announce(text: str) -> str:
    """Make a short one off announcement immediately.
    The running app ducks the music and restores the previous volume."""
    from .tts_worker import isolated_announcement

    if not text.strip():
        return json.dumps({"error": "Announcement text cannot be empty"})
    response = _control({"action": "ping"})
    if "error" in response:
        return json.dumps(response)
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
            "If the user has no clip, present several candidates and ask which they want to clone. "
            "Use about 10 seconds of the target voice alone, without music or other speakers."
        )
    if not transcript_set:
        steps.append(
            "For the chosen clip, draft the exact transcript and ask the user to verify it "
            "only if you can natively understand audio. Otherwise ask the user for the exact "
            "transcript. Save the chosen clip and verified transcript with reverb_configure."
        )
    if engine_choice() not in ("auto", "reverb"):
        steps.append(
            "Advise the user that Reverb TTS only takes a few minutes to setup if their computer can support it, "
            "and that you can help them set it up. It is the best way to experience the DJ feature"
        )
    if not runtime_installed:
        steps.append(
            "The first announcement downloads the Reverb runtime and model. "
            "If the automatic installation fails, help the user install Reverb-TTS. "
            "This is several GB. If you close Refrain the download will Stop. "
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
    """Queue song introductions or track commentary without blocking.
    Queue before playback; Refrain speaks at that track's next start. Each
    announcement plays once. Use clear_announcements to cancel."""
    if not text.strip():
        return json.dumps({"error": "Announcement text cannot be empty"})
    if _lib().get(track_id) is None:
        return json.dumps({"error": f"Unknown track ID: {track_id}"})
    return json.dumps(
        _control({"action": "queue_announcement", "text": text, "track_id": track_id})
    )


@server.tool()
def queue_announcements(entries: list[dict]) -> str:
    """Queue a batch of introductions. Each entry needs an integer track_id and nonempty text."""
    for index, entry in enumerate(entries):
        track_id = entry.get("track_id")
        text = entry.get("text")
        if type(track_id) is not int or not isinstance(text, str) or not text.strip():
            return json.dumps({"error": f"Invalid announcement at index {index}"})
        if _lib().get(track_id) is None:
            return json.dumps({"error": f"Unknown track ID: {track_id}", "index": index})
    if not entries:
        return json.dumps({"announcements": []})
    response = _control({"action": "queue_announcements", "entries": entries})
    if "announcements" not in response and "error" not in response:
        response = {"error": "Refrain did not report queued announcements"}
    return json.dumps(response)


@server.tool()
def clear_announcements(track_id: int | None = None) -> str:
    """Clear waiting announcements for one track or all tracks and return the count."""
    response = _control({"action": "clear_announcements", "track_id": track_id})
    if "cleared" not in response and "error" not in response:
        response = {"error": "Refrain did not report how many announcements it cleared"}
    return json.dumps(response)


@server.tool()
def announcement_status() -> str:
    """Report queued intros, preparation, and the track waiting to start."""
    return json.dumps(_control({"action": "announcement_status"}))


@server.tool()
def playback_status() -> str:
    """Current track, playback state, position and remaining seconds.
    Use announcement_status to check for a deferred start."""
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
    """Start playing a playlist in the running app, replacing the queue."""
    response = _control({"action": "play_playlist", "playlist_id": playlist_id, "shuffle": shuffle})
    if "error" in response:
        return json.dumps(response)
    if "state" not in response:
        return json.dumps({"error": "Refrain did not report a playback state"})
    return json.dumps({"playlist_id": playlist_id, **response})


@server.tool()
def play_tracks(track_ids: list[int]) -> str:
    """Play an arbitrary ordered list of track IDs as the queue, without
    needing to create a playlist first."""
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
    except OSError as exc:
        log.warning("Could not launch the Refrain GUI", exc_info=True)
        return str(exc)


def main():
    logging.basicConfig(level=logging.WARNING)
    if not json.loads(app_status()).get("running"):
        _launch_gui()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
