"""Headless playback tests using mpv's null audio output."""

import logging
import shutil
import time

import pytest
from conftest import make_audio, requires_ffmpeg

from refrain.player import Player

pytestmark = pytest.mark.skipif(shutil.which("mpv") is None, reason="mpv not installed")


@pytest.fixture
def player():
    events = []
    p = Player(on_event=lambda n, v: events.append((n, v)), audio_output="null")
    p.events = events
    yield p
    p.close()


def _wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@requires_ffmpeg
@pytest.mark.parametrize("suffix", [".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav"])
def test_play_decodes_all_formats(player, tmp_path, suffix):
    path = make_audio(tmp_path / f"tone{suffix}", seconds=2.0)
    player.play(path)
    assert _wait_for(lambda: player.duration > 0), f"no duration for {suffix}"
    assert _wait_for(lambda: player.position > 0), f"no progress for {suffix}"


@requires_ffmpeg
def test_transport_controls(player, tmp_path):
    path = make_audio(tmp_path / "tone.flac", seconds=5.0)
    player.play(path)
    assert _wait_for(lambda: player.position > 0)

    player.pause(True)
    assert player.paused
    player.toggle_pause()
    assert not player.paused

    player.seek(2.0)
    assert _wait_for(lambda: player.position >= 1.9)

    player.set_volume(40)
    player.stop()
    assert player.current_path is None


@requires_ffmpeg
def test_equalizer_chain_applies_without_error(player, tmp_path, caplog):
    caplog.set_level(logging.ERROR, logger="refrain.player")
    path = make_audio(tmp_path / "tone.flac", seconds=3.0)
    player.play(path)
    player.set_equalizer(-6.0, [3, 2, 1, 0, -1, -2, 0, 1, 2, 3])
    assert _wait_for(lambda: player.position > 0)
    player.set_equalizer(0.0, [0.0] * 10)  # bypass
    assert _wait_for(lambda: player.position > 0)
    assert not caplog.records


def test_events_emitted(player, tmp_path):
    path = make_audio(tmp_path / "tone.flac", seconds=1.0)
    player.play(path)
    assert _wait_for(lambda: any(n == "state" for n, _ in player.events))
    assert _wait_for(lambda: any(n == "duration" for n, _ in player.events))
