"""ListenBrainz scrobbling.

Submits "playing_now" when a track starts and a "single" listen once the
track qualifies (played for at least half its duration or 4 minutes,
whichever comes first, per the usual scrobble rule). All network I/O runs on
a daemon thread; playback never blocks on the network.
"""

import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

API_URL = "https://api.listenbrainz.org/1/submit-listens"
VALIDATE_URL = "https://api.listenbrainz.org/1/validate-token"


def track_metadata(track):
    """Build a ListenBrainz track_metadata payload from a Track/Tags object."""
    return {
        "artist_name": track.artist or "Unknown Artist",
        "track_name": track.title,
        "release_name": track.album or "",
        "additional_info": {
            "media_player": "Refrain",
            "duration_ms": int((track.duration or 0) * 1000),
        },
    }


def qualifies_for_scrobble(elapsed_seconds, duration_seconds):
    """Standard rule: half the track or 4 minutes, whichever is shorter."""
    if duration_seconds <= 0:
        return elapsed_seconds >= 30
    return elapsed_seconds >= min(240.0, duration_seconds / 2.0)


def validate_token(token):
    """Return (ok, username_or_error). Performs network I/O."""
    request = urllib.request.Request(VALIDATE_URL, headers={"Authorization": f"Token {token}"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read())
        if data.get("valid"):
            return True, data.get("user_name", "")
        return False, data.get("message", "invalid token")
    except Exception as exc:
        return False, str(exc)


class Scrobbler:
    def __init__(self, token="", enabled=True, on_status=None):
        self.token = token
        self.enabled = enabled
        self.on_status = on_status
        self._queue = queue.Queue()
        self._current = None  # (track, started_epoch, started_monotonic)
        self._thread = threading.Thread(target=self._worker, name="scrobbler", daemon=True)
        self._thread.start()

    def configure(self, token, enabled):
        self.token = token
        self.enabled = enabled

    def _status(self, message):
        if self.on_status:
            try:
                self.on_status(message)
            except Exception:
                log.exception("scrobble status callback failed")

    # ------------------------------------------------------------------ events

    def track_started(self, track):
        if not self.enabled or not self.token:
            return
        self._current = (track, int(time.time()), time.monotonic())
        self._queue.put(("playing_now", {"track_metadata": track_metadata(track)}))

    def track_stopped(self):
        """Call when playback stops, the track ends, or another track starts."""
        if self._current is None:
            return
        track, started_epoch, started_mono = self._current
        self._current = None
        if not self.enabled or not self.token:
            return
        elapsed = time.monotonic() - started_mono
        if qualifies_for_scrobble(elapsed, track.duration or 0):
            self._queue.put(
                (
                    "single",
                    {"listened_at": started_epoch, "track_metadata": track_metadata(track)},
                )
            )

    # ------------------------------------------------------------------ network

    def _worker(self):
        while True:
            listen_type, payload = self._queue.get()
            if listen_type == "shutdown":
                self._queue.task_done()
                return
            try:
                self._submit(listen_type, payload)
                if listen_type == "single":
                    self._status(f"Scrobbled: {payload['track_metadata']['track_name']}")
            except Exception as exc:
                log.warning("ListenBrainz submit failed: %s", exc)
                # A failed "playing_now" is cosmetic; only tell the user when
                # an actual scrobble (a "single" listen) could not be sent.
                if listen_type == "single":
                    self._status(f"Scrobble failed: {exc}")
            finally:
                self._queue.task_done()

    def _submit(self, listen_type, payload):
        body = json.dumps({"listen_type": listen_type, "payload": [payload]}).encode()
        request = urllib.request.Request(
            API_URL,
            data=body,
            headers={
                "Authorization": f"Token {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            # ListenBrainz can take well over 10 seconds to answer; this runs
            # on the worker thread, so a generous timeout costs nothing.
            with urllib.request.urlopen(request, timeout=30):
                pass
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace").strip()
            raise RuntimeError(f"ListenBrainz HTTP {exc.code}: {detail or exc.reason}") from exc

    def close(self):
        self.track_stopped()
        self._queue.put(("shutdown", None))
