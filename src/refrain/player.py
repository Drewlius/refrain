"""Playback engine built on libmpv.

Audio goes to PipeWire (mpv's native ``pipewire`` output).  The EQ/preamp
chain is applied through mpv's audio-filter graph.  This module is Qt-free;
state changes are reported through an optional callback so it can be tested
headlessly and driven from any UI toolkit.
"""

import locale
import logging
from collections.abc import Callable

# libmpv requires a C numeric locale (it uses strtod internally).
locale.setlocale(locale.LC_NUMERIC, "C")

import mpv

from .eq import build_filter_chain

log = logging.getLogger(__name__)

# Events delivered to the callback: (name, value)
#   "state": "playing" | "paused" | "stopped" | "ended"
#   "position": seconds (float)
#   "duration": seconds (float)
#   "error": message (str)
EventCallback = Callable[[str, object], None]


class Player:
    def __init__(self, on_event=None, audio_output="pipewire"):
        self.on_event = on_event
        self._path = None
        self._ended = False
        self._eq = (0.0, [0.0] * 10)
        # Qt resets the locale on QApplication startup; set it again right
        # before creating the mpv handle.
        locale.setlocale(locale.LC_NUMERIC, "C")
        self._mpv = mpv.MPV(
            video=False,
            audio_display="no",
            terminal=False,
            input_default_bindings=False,
            input_vo_keyboard=False,
            ytdl=False,
            ao=audio_output,
            audio_client_name="Refrain",
            keep_open="yes",
            gapless_audio="yes",
        )
        self._mpv.observe_property("time-pos", self._on_time_pos)
        self._mpv.observe_property("duration", self._on_duration)
        self._mpv.observe_property("pause", self._on_pause)
        self._mpv.observe_property("eof-reached", self._on_eof)

    # ------------------------------------------------------------------ events

    def _emit(self, name, value):
        if self.on_event:
            try:
                self.on_event(name, value)
            except Exception:
                log.exception("Player event callback failed")

    def _on_time_pos(self, _name, value):
        if value is not None:
            self._emit("position", float(value))

    def _on_duration(self, _name, value):
        if value is not None:
            self._emit("duration", float(value))

    def _on_pause(self, _name, value):
        if value is None or self._path is None:
            return
        self._emit("state", "paused" if value else "playing")

    def _on_eof(self, _name, value):
        if value:
            self._emit("state", "ended")

    # ------------------------------------------------------------------ transport

    def play(self, path):
        path = str(path)
        self._path = path
        self._ended = False
        try:
            self._mpv.command("loadfile", path, "replace")
            self._mpv.pause = False
            self._apply_eq()
            self._emit("state", "playing")
        except Exception as exc:
            self._emit("error", str(exc))
            raise

    def pause(self, paused=True):
        self._mpv.pause = paused

    def toggle_pause(self):
        if self._path is not None:
            self._mpv.pause = not self._mpv.pause

    def stop(self):
        self._path = None
        self._mpv.command("stop")
        self._emit("state", "stopped")

    def seek(self, seconds):
        if self._path is not None:
            self._mpv.command("seek", max(0.0, float(seconds)), "absolute")

    @property
    def position(self):
        return float(self._mpv.time_pos or 0.0)

    @property
    def duration(self):
        return float(self._mpv.duration or 0.0)

    @property
    def paused(self):
        return bool(self._mpv.pause)

    @property
    def current_path(self):
        return self._path

    # ------------------------------------------------------------------ audio

    def set_volume(self, percent):
        """Output volume, 0–100 (separate from the EQ preamp)."""
        self._mpv.volume = max(0.0, min(100.0, float(percent)))

    def set_equalizer(self, preamp_db, gains):
        self._eq = (preamp_db, list(gains))
        self._apply_eq()

    def _apply_eq(self):
        chain = build_filter_chain(*self._eq)
        try:
            self._mpv.command("af", "set", chain)
        except Exception:
            log.exception("Failed to apply EQ chain: %s", chain)

    # ------------------------------------------------------------------ teardown

    def close(self):
        try:
            self._mpv.terminate()
        except Exception:
            log.exception("Error terminating mpv")
