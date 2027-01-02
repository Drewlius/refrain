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
from .dj import dj_preferences
from .library import Library
from .system_info import system_report

log = logging.getLogger(__name__)

server = MCPServer(
    name="refrain",
    instructions=(
        "Search the local music library and manage MCP-owned playlists with or without "
        "the Refrain app open. Use app_status before sending playback or announcement commands. "
        "When asked to DJ, call dj_settings before building each session playlist. "
        "Use the requested playlist size and announcement interval as defaults unless the user "
        "specifies otherwise. Queue intros only at those positions before starting playback. "
        "If play_playlist returns "
        "waiting_for_announcement, use announcement_status to follow the deferred start. "
        "Use announce for a one-off message."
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
    """Search by title, artist, album or genre. An empty query matches the whole library.
    Returns tracks, the total match count, and the zero-based offset. Limit is clamped to
    1–500. Compact tracks contain ID, title, artist, and album."""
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
    """Create an MCP-owned playlist, optionally with tracks in the supplied order.
    An unknown track ID rejects creation. Duplicate track IDs are skipped.
    Returns the playlist ID, name, and number of tracks inserted."""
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
    """Append tracks to an MCP-owned playlist and return the number inserted.
    Unknown track IDs reject the update. Duplicate and existing entries are skipped."""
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
    """Remove entries from an MCP-owned playlist and return the number removed.
    Unknown track IDs reject the update. Duplicate and absent entries are skipped.
    Audio files stay in the library."""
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
    """Return tracks in playlist order. An empty or unknown playlist returns an empty list."""
    return json.dumps(_track_dicts(_lib().playlist_tracks(playlist_id)))


@server.tool()
def delete_playlist(playlist_id: int) -> str:
    """Delete an MCP-owned playlist. Returns deleted=true on success or deleted=false with an
    error for a missing or protected playlist. Audio files stay in the library."""
    try:
        deleted = _lib().delete_playlist(playlist_id, require_mcp_owner=True)
    except (ValueError, OverflowError, sqlite3.Error) as exc:
        return json.dumps({"deleted": False, "error": str(exc)})
    _notify_playlists_changed()
    return json.dumps({"deleted": deleted, "playlist_id": playlist_id})


@server.tool()
def top_tracks(limit: int = 25) -> str:
    """Most-played tracks with play counts and last-played timestamps.
    Limit is clamped to 1–500. The plays and play_count fields report the same count."""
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
    """Return qualified listens, newest first. A listen qualifies at half the track duration
    or four minutes, whichever comes first. Limit is clamped to 1–500."""
    rows = _lib().recent_plays(max(1, min(limit, 500)))
    tracks = _track_dicts(row["track"] for row in rows)
    return json.dumps([dict(track, played_at=row["played_at"]) for track, row in zip(tracks, rows)])


# ---------------------------------------------------------------------- playback


@server.tool()
def playback_control(method: PlaybackMethod) -> str:
    """Send PlayPause, Next, Previous, or Stop to the running app via MPRIS.
    Returns the dispatched method. Use playback_status for the resulting player state."""
    try:
        _mpris_call(method.value)
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"ok": method.value})


@server.tool()
def app_status() -> str:
    """Check the GUI's MPRIS service and control socket. Running means MPRIS responded.
    Ready means the control socket also responded."""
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
    """Launch the Refrain GUI if MPRIS is unavailable. A successful launch request returns
    state=starting. Check app_status for readiness."""
    status = json.loads(app_status())
    if status.get("running"):
        return json.dumps(
            {"started": False, "running": True, "playback_status": status.get("playback_status")}
        )
    error = _launch_gui()
    return json.dumps({"error": error} if error else {"state": "starting"})


@server.tool()
def dj_settings() -> str:
    """Read the user's DJ session preferences before assembling a set.
    Select playlist_size distinct tracks when available. At announcement_interval=1, queue an
    opener and an intro for every track; for N > 1, queue the opener and an intro after every N
    tracks. At 0, queue no automatic intros. Volume and ducking are applied by Refrain."""
    from PySide6.QtCore import QSettings

    return json.dumps(dj_preferences(QSettings("Refrain", "Refrain")))


@server.tool()
def announce(text: str) -> str:
    """Synthesize a one-off announcement and submit it to the running app. Waits for synthesis
    and returns the engine used and the audio duration. The app ducks music during speech
    and restores volume afterward. Speech uses the first 500 characters."""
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
    """Read the saved Reverb settings, runtime status, hardware report, and setup steps.
    Configured means a reference path and transcript are saved. Ready to test also
    requires Auto or Reverb to be selected. Settings are unchanged."""
    from .runtime import runtime_dir
    from .tts import _settings, engine_choice, reverb_config, reverb_quality_configured

    config = reverb_config()
    transcript = config["transcript"]
    reference_set = bool(config["reference"])
    transcript_set = isinstance(transcript, str) and bool(transcript.strip())
    configured = reference_set and transcript_set
    quality_configured = reverb_quality_configured()
    runtime_installed = (
        importlib.util.find_spec("reverb_tts") is not None
        or (runtime_dir(_settings().value("tts/reverb/backend", "auto")) / ".complete").is_file()
    )
    engine = engine_choice()
    ready_to_test = configured and engine in ("auto", "reverb")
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
    if engine not in ("auto", "reverb"):
        steps.append(
            f"The selected engine is {engine}. Ask the user whether to select Reverb before testing it."
        )
    if not runtime_installed:
        steps.append(
            "The first Reverb synthesis installs the runtime and downloads model files. "
            "Allow several GB of disk space for the downloads."
        )
    system = system_report()
    if not quality_configured:
        steps.append(
            "No model quality is saved. "
            f"Save recommended_quality ({system['recommended_quality']}) with reverb_configure. "
            "Use it as the starting quality."
        )
    if not system["gpu"]:
        steps.append("No GPU was detected. CPU synthesis can take longer.")
    if not runtime_installed and system["disk_free_gb"] < 15:
        steps.append(
            f"{system['disk_free_gb']} GB of disk space is free. "
            "Check available space before the first Reverb synthesis."
        )
    if ready_to_test:
        steps.append(
            "Once app_status reports ready, call announce with a short test sentence. "
            "Check the returned engine. Auto can fall back to Piper or espeak if Reverb fails. "
            "Report the result and get the user's approval before changing their engine."
        )
    return json.dumps(
        {
            "engine": engine,
            "configured": configured,
            "reference_set": reference_set,
            "transcript_set": transcript_set,
            "variant": config["variant"],
            "quality_configured": quality_configured,
            "runtime_installed": runtime_installed,
            "ready_to_test": ready_to_test,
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
    """Save the supplied DJ voice settings for subsequent synthesis. Omit settings to keep.
    Variant accepts int4, int8, fp16, or fp32. Engine accepts auto, reverb, piper,
    or espeak. Reference is the user-selected clip path. Transcript is the exact
    speech in that clip. Change saved selections only at the user's request.
    Use the recommended starting variant when reverb_setup reports no saved quality."""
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
    """Queue a one-shot intro for a track ID from the library. Submit it before playback.
    Returns when queued. Synthesis runs in the background and uses the first 500 characters.
    Use announcement_status to check preparation and clear_announcements to cancel."""
    if not text.strip():
        return json.dumps({"error": "Announcement text cannot be empty"})
    if _lib().get(track_id) is None:
        return json.dumps({"error": f"Unknown track ID: {track_id}"})
    return json.dumps(
        _control({"action": "queue_announcement", "text": text, "track_id": track_id})
    )


@server.tool()
def queue_announcements(entries: list[dict]) -> str:
    """Queue one-shot intros in one request before starting playback. Each entry has a library
    track_id (integer) and nonempty text (string). All entries are validated before queueing.
    Returns one result per entry in input order. Synthesis runs in the background and uses the
    first 500 characters of each intro."""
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
    """Clear waiting announcements for one track ID or omit it to clear all waiting announcements.
    Returns the number cleared. An announcement already speaking continues."""
    response = _control({"action": "clear_announcements", "track_id": track_id})
    if "cleared" not in response and "error" not in response:
        response = {"error": "Refrain did not report how many announcements it cleared"}
    return json.dumps(response)


@server.tool()
def announcement_status() -> str:
    """Report pending announcement count, queued track IDs, synthesis and speaking status,
    and the deferred track ID if a song is waiting for its intro."""
    return json.dumps(_control({"action": "announcement_status"}))


@server.tool()
def playback_status() -> str:
    """Read the MPRIS playback state, track metadata, and timing in seconds. If the player is
    stopped after queueing intros, check announcement_status for a deferred start."""
    try:
        metadata = _mpris_get("Metadata")
        position = _mpris_get("Position") / 1_000_000 if metadata else 0.0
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
    """Replace the playback queue with the playlist and select its first track. Shuffle=true
    enables shuffle for subsequent tracks. Returns started or waiting_for_announcement.
    Missing and empty playlists return an error. Use announcement_status while waiting."""
    response = _control({"action": "play_playlist", "playlist_id": playlist_id, "shuffle": shuffle})
    if "error" in response:
        return json.dumps(response)
    if "state" not in response:
        return json.dumps({"error": "Refrain did not report a playback state"})
    return json.dumps({"playlist_id": playlist_id, **response})


@server.tool()
def play_tracks(track_ids: list[int]) -> str:
    """Replace the playback queue with the supplied library tracks in order, skipping unknown
    IDs. The queued field counts IDs requested. Use playback_status and announcement_status
    to check the resulting playback state."""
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
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
