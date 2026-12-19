"""Scrobbler logic tests (no real network)."""

import time

from refrain.library import Track
from refrain.scrobbler import Scrobbler, qualifies_for_scrobble, track_metadata


def _track(duration=200.0):
    return Track(
        id=1,
        path="/music/song.flac",
        title="Song",
        artist="Artist",
        album="Album",
        duration=duration,
    )


def test_scrobble_rule():
    assert not qualifies_for_scrobble(50, 200)
    assert qualifies_for_scrobble(100, 200)  # half of 200s
    assert qualifies_for_scrobble(240, 1000)  # 4-minute cap
    assert not qualifies_for_scrobble(239, 1000)
    assert qualifies_for_scrobble(10, 15)  # short tracks
    assert qualifies_for_scrobble(31, 0)  # unknown duration fallback


def test_metadata_payload():
    meta = track_metadata(_track())
    assert meta["artist_name"] == "Artist"
    assert meta["track_name"] == "Song"
    assert meta["release_name"] == "Album"
    assert meta["additional_info"]["duration_ms"] == 200000
    assert meta["additional_info"]["media_player"] == "Refrain"


def _scrobbler(token="t", enabled=True):
    """Scrobbler whose network call is captured instead of performed."""
    jobs = []
    s = Scrobbler(token=token, enabled=enabled)
    s._submit = lambda listen_type, payload: jobs.append((listen_type, payload))
    s._jobs = jobs
    return s


def _collect(scrobbler):
    scrobbler._queue.join()  # wait for the worker to drain
    return list(scrobbler._jobs)


def test_start_and_qualifying_stop():
    s = _scrobbler()
    s.track_started(_track())
    time.sleep(0.05)
    s._current = (s._current[0], s._current[1], time.monotonic() - 150)  # fake elapsed
    s.track_stopped()
    jobs = _collect(s)
    types = [j[0] for j in jobs]
    assert types == ["playing_now", "single"]
    assert jobs[1][1]["listened_at"] > 0


def test_short_play_not_scrobbled():
    s = _scrobbler()
    s.track_started(_track())
    s.track_stopped()  # only milliseconds elapsed
    types = [j[0] for j in _collect(s)]
    assert types == ["playing_now"]


def test_playing_now_failure_is_not_user_visible_but_scrobble_failure_is():
    messages = []
    s = Scrobbler(token="t", enabled=True, on_status=messages.append)

    def fail(listen_type, payload):
        raise RuntimeError("ListenBrainz HTTP 500")

    s._submit = fail
    s.track_started(_track())
    s._queue.join()
    assert messages == []
    s._current = (s._current[0], s._current[1], time.monotonic() - 150)
    s.track_stopped()
    s._queue.join()
    assert messages and messages[0].startswith("Scrobble failed")


def test_disabled_or_tokenless_is_noop():
    for s in (_scrobbler(token=""), _scrobbler(enabled=False)):
        s.track_started(_track())
        s.track_stopped()
        assert _collect(s) == []


def test_switching_tracks_scrobbles_previous():
    s = _scrobbler()
    s.track_started(_track())
    s._current = (s._current[0], s._current[1], time.monotonic() - 150)
    s.track_stopped()
    s.track_started(_track())
    types = [j[0] for j in _collect(s)]
    assert types == ["playing_now", "single", "playing_now"]
