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
import re
import subprocess
import sys
from contextlib import ExitStack
from enum import StrEnum
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .control import send_command
from .library import Library

log = logging.getLogger(__name__)

server = MCPServer(
    name="refrain",
    instructions=(
        "Control the Refrain music player. Search the local library, create and "
        "edit playlists (the app picks up changes automatically), and control "
        "playback of the running app. Use app_status to check app readiness. "
        "Start playlists with play_playlist or tracks with play_tracks. Use "
        "play_or_pause to toggle playback. For song introductions or track "
        "commentary, use queue_announcement before playback; it is non-blocking "
        "and fires at track start. Use announce for an immediate interruption. "
        "If an announcement tool returns an error or the user reports a "
        "problem with an announcement, call reverb_setup for the Reverb-TTS "
        "configuration status and setup steps. You cannot hear the audio. "
        "The cloned voice the user selected in Reverb is by far the best "
        "experience and the highest recommended option. If the user gives "
        "you a reference clip and its exact transcript, save them with "
        "reverb_configure. Do not change the user's chosen engine or model "
        "quality on your own initiative. A recommended_quality from "
        "reverb_setup is only a fallback after an actual failure, such as "
        "running out of GPU memory."
    ),
)


class PlaybackAction(StrEnum):
    """Playback actions exposed to MCP clients.

    These are not MPRIS method names. ``playback_control`` maps each action
    to the MPRIS method that implements it.
    """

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


def _notify_playlists_changed():
    """Refresh the running app after a database playlist change.

    Playlist tools must still succeed when the GUI is closed, so a missing
    control socket is expected and ignored. Other notification failures are
    worth logging.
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
    """Search tracks by title, artist, album or genre. Empty query lists all.
    Returns JSON with track IDs for use with the playlist tools."""
    tracks = _lib().tracks(query)[: max(1, min(limit, 500))]
    return json.dumps(_track_dicts(tracks))


# ---------------------------------------------------------------------- playlists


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
    """Most-played tracks with play counts and last-played timestamps.
    Great for building playlists around the user's proven favorites."""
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
    """Most recent qualified listens (half the track or 4 minutes), newest first."""
    rows = _lib().recent_plays(limit)
    tracks = _track_dicts(row["track"] for row in rows)
    return json.dumps([dict(track, played_at=row["played_at"]) for track, row in zip(tracks, rows)])


# ---------------------------------------------------------------------- playback


@server.tool()
def playback_control(action: PlaybackAction) -> str:
    """Control playback with a PlaybackAction.

    MCP clients send one of the PlaybackAction values. Each action maps to
    a differently named method on the MPRIS player interface.
    """
    try:
        _mpris_call(_MPRIS_METHOD_BY_ACTION[action])
    except Exception as exc:
        return json.dumps({"error": str(exc), "hint": "Is Refrain running?"})
    return json.dumps({"ok": action.value})


@server.tool()
def app_status() -> str:
    """Check whether Refrain is running and ready for control commands."""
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
    """Speak a short one-off interruption immediately.
    The running app ducks the music and restores the previous volume."""
    from .tts_worker import isolated_announcement

    try:
        engine, wav, duration = isolated_announcement(text)
    except Exception as exc:
        return json.dumps({"error": str(exc)})

    error = _control({"action": "play_announcement", "wav": wav, "duration": duration})
    if error:
        return json.dumps(error)
    return json.dumps({"announced": text, "engine": engine, "duration_s": duration})


def _recommended_quality(vram_gb):
    if vram_gb >= 12:
        return "fp32"
    if vram_gb >= 8:
        return "fp16"
    return "int8"


_GPU_VENDORS = {
    "0x10de": "NVIDIA",
    "0x1002": "AMD",
    "0x8086": "Intel",
}


def _read_text(path):
    try:
        return path.read_text().strip()
    except Exception:
        return ""


def _nvidia_gpu():
    """Name and VRAM from nvidia-smi, used only for NVIDIA hardware."""
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        ).stdout.strip()
        name, memory = output.splitlines()[0].split(",")
        return name.strip(), round(int(memory.strip()) / 1024, 1)
    except Exception:
        log.debug("nvidia-smi unavailable", exc_info=True)
        return None


def _lspci_gpu_name(vendor):
    """Marketing name for a GPU vendor from lspci, when available."""
    try:
        output = subprocess.run(
            ["lspci"],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        ).stdout
    except Exception:
        log.debug("lspci unavailable", exc_info=True)
        return None
    for line in output.splitlines():
        if not any(
            kind in line
            for kind in ("VGA compatible controller", "3D controller", "Display controller")
        ):
            continue
        if vendor == "AMD" and not any(word in line for word in ("AMD", "ATI")):
            continue
        if vendor != "AMD" and vendor not in line:
            continue
        return line.split(":", 2)[-1].strip()
    return None


def _detect_gpu(drm_root=None):
    """Detect any vendor's GPU from the Linux DRM subsystem.

    Vendor and dedicated VRAM come from sysfs where the driver exposes
    them. Vendor-specific tools are only a fallback for details sysfs
    does not provide, never the sole detection path.
    """
    if drm_root is None:
        drm_root = Path("/sys/class/drm")
    for card in sorted(drm_root.iterdir() if drm_root.exists() else []):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        vendor = _GPU_VENDORS.get(_read_text(device / "vendor").lower())
        if vendor is None:
            continue
        vram_gb = 0.0
        for filename in ("mem_info_vram_total", "mem_info_vis_vram_total"):
            raw = _read_text(device / filename)
            if raw.isdigit():
                vram_gb = round(int(raw) / 1024**3, 1)
                break
        name = vendor
        if vendor == "NVIDIA" and not vram_gb:
            details = _nvidia_gpu()
            if details is not None:
                name, vram_gb = details
        if name == vendor:
            name = _lspci_gpu_name(vendor) or vendor
        return name, vram_gb
    return None, 0.0


def _system_report():
    """Hardware facts that decide whether Reverb will run well here."""
    import shutil

    gpu, vram_gb = _detect_gpu()
    ram_gb = 0.0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                ram_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
                break
    except Exception:
        log.debug("could not read /proc/meminfo", exc_info=True)
    disk_free_gb = round(shutil.disk_usage(Path.home()).free / 1024**3, 1)
    recommended = _recommended_quality(vram_gb)
    return {
        "gpu": gpu,
        "vram_gb": vram_gb,
        "ram_gb": ram_gb,
        "disk_free_gb": disk_free_gb,
        "recommended_quality": recommended,
    }


@server.tool()
def reverb_setup() -> str:
    """Reverb-TTS setup status and step-by-step setup guidance.

    Call this when an announcement tool returns an error, the user reports
    an announcement problem, or Reverb has never been configured. It changes
    nothing; it reports what is missing and the exact steps to finish setup."""
    from .runtime import RUNTIME_DIR
    from .tts import engine_choice, reverb_config

    config = reverb_config()
    reference_set = bool(config["reference"])
    transcript_set = bool(config["transcript"].strip())
    configured = reference_set and transcript_set
    runtime_installed = (
        importlib.util.find_spec("reverb_tts") is not None or (RUNTIME_DIR / ".complete").is_file()
    )
    steps = []
    if not reference_set:
        steps.append(
            "User step, you cannot do this part: ask the user to pick a "
            "Reference clip, 3 to 10 seconds of only the target voice "
            "speaking, with no music or other speakers, in Settings under "
            "DJ Voice. Choosing the voice is theirs. If they instead give "
            "you the clip path and the exact words spoken in it, save "
            "both yourself with reverb_configure."
        )
    if not transcript_set:
        steps.append(
            "The Transcript must be the exact words spoken in that clip, "
            "word for word. Extra or missing words garble the cloned voice."
        )
    if engine_choice() not in ("auto", "reverb"):
        steps.append(
            "Set Engine to Reverb-TTS voice clone with reverb_configure. "
            "Do not tell the user to click through Settings for anything a tool can save."
        )
    if not runtime_installed:
        steps.append(
            "The first announcement downloads the Reverb runtime (several "
            "GB) and the model weights by itself. Tell the user not to "
            "close Refrain until that finishes, or the download stops."
        )
    system = _system_report()
    if not system["gpu"]:
        steps.append(
            "No GPU was detected. Reverb still runs, on the CPU, "
            "which works but is slow, so expect announcements to take a "
            "while to generate. Keep the user's cloned voice and chosen "
            "quality: that is by far the best experience. Only as a last "
            "resort, if CPU generation is unusably slow, reverb_configure "
            f"can lower the Model quality to {system['recommended_quality']}, "
            "which is the same Reverb model at lower precision, not a "
            "different engine."
        )
    elif config["variant"] in ("fp32", "fp16") and system["vram_gb"] < 12:
        steps.append(
            f"This GPU has {system['vram_gb']} GB of VRAM, which is tight "
            f"for the {config['variant']} Model quality. Keep the user's "
            "chosen quality if it works: their cloned voice at their "
            "setting is by far the best experience. Only as a last "
            "resort, after announcements actually run out of GPU memory, "
            f"call reverb_configure with {system['recommended_quality']}. "
            "That is the same Reverb model at lower precision, not a "
            "different engine."
        )
    if system["disk_free_gb"] < 15:
        steps.append(
            f"Only {system['disk_free_gb']} GB of disk space is free. The "
            "Reverb runtime and model need several GB; free up space "
            "before the first announcement or the download will fail."
        )
    steps.append(
        "Then call announce with a short test sentence. An explicitly "
        "selected Reverb engine reports its real error and never silently "
        "falls back to another voice, so pass any error back to the user "
        "word for word."
    )
    return json.dumps(
        {
            "engine": engine_choice(),
            "configured": configured,
            "reference_set": reference_set,
            "transcript_set": transcript_set,
            "variant": config["variant"],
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
    """Save DJ voice settings: Reverb quality, engine, reference, transcript.

    Give only the values to change. Saving a setup the user asked for,
    including a reference clip path and its exact transcript, is a normal
    configuration path. Do not override an existing user selection on your
    own initiative. In particular, only change an existing quality after
    an actual failure, such as running out of GPU memory. Quality is int4,
    int8, fp16, or fp32. Changes apply from the next announcement."""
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
    error = _control({"action": "queue_announcement", "text": text, "track_id": track_id})
    if error:
        return json.dumps(error)
    return json.dumps({"queued_for_track": track_id, "text": text, "one_shot": True})


@server.tool()
def clear_announcements(track_id: int | None = None) -> str:
    """Clear waiting announcements for one track, or all tracks when omitted.
    Does not interrupt an announcement already playing."""
    error = _control({"action": "clear_announcements", "track_id": track_id})
    if error:
        return json.dumps(error)
    return json.dumps({"cleared": track_id if track_id is not None else "all"})


@server.tool()
def playback_status() -> str:
    """Current track, playback state, position and remaining seconds.
    Not needed for queued announcement timing."""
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
    """Play an arbitrary ordered list of track IDs as the queue, without
    needing to create a playlist first."""
    error = _control({"action": "play_tracks", "track_ids": track_ids})
    if error:
        return json.dumps(error)
    return json.dumps({"queued": len(track_ids)})


def _ensure_app_running():
    """Launch the Refrain GUI if an agent starts this server without it.

    A client may pool several of these servers at once, so the launch is
    serialised with a file lock and the launcher waits for the GUI to own
    its bus name before the others re-check and stand down.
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
