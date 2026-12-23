"""MPRIS2 D-Bus service (org.mpris.MediaPlayer2.refrain).

Implemented with Gio's GDBus on a dedicated GLib main-loop thread, so desktop
media modules (KDE/GNOME panels, playerctl, media keys) can control Refrain.
This module is Qt-free; callbacks are invoked on the D-Bus thread and the GUI
marshals them onto its own thread with queued signals.
"""

import logging
import threading

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

BUS_NAME = "org.mpris.MediaPlayer2.refrain"
OBJECT_PATH = "/org/mpris/MediaPlayer2"

_XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek">
      <arg type="x" name="Offset" direction="in"/>
    </method>
    <method name="SetPosition">
      <arg type="o" name="TrackId" direction="in"/>
      <arg type="x" name="Position" direction="in"/>
    </method>
    <method name="OpenUri">
      <arg type="s" name="Uri" direction="in"/>
    </method>
    <signal name="Seeked">
      <arg type="x" name="Position"/>
    </signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="read"/>
    <property name="Rate" type="d" access="read"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""


class MprisService:
    """Publishes the player on the session bus.

    ``callbacks`` (all optional): play, pause, play_pause, next, previous,
    stop, quit, raise_, seek(offset_us), set_position(position_us),
    open_uri(uri), set_volume(volume), set_shuffle(shuffle),
    get_position() -> microseconds.
    """

    def __init__(self, callbacks=None):
        self.callbacks = callbacks or {}
        self.playback_status = "Stopped"
        self.loop_status = "None"
        self.shuffle = False
        self.volume = 1.0
        self.metadata = {}
        self._loop = None
        self._thread = None
        self._conn = None
        self._node = Gio.DBusNodeInfo.new_for_xml(_XML)
        self._registration_ids = []
        self._owner_id = 0
        self._started = threading.Event()

    # ------------------------------------------------------------------ lifecycle

    def start(self):
        if self._thread:
            return True
        self._thread = threading.Thread(target=self._run, name="mpris", daemon=True)
        self._thread.start()
        self._started.wait(timeout=5)
        return self._conn is not None

    def _run(self):
        # A private thread-default context is required: Qt's event dispatcher
        # interferes with the shared default context's name acquisition.
        self._ctx = GLib.MainContext.new()
        self._ctx.push_thread_default()
        self._loop = GLib.MainLoop.new(self._ctx, False)
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION,
            BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired,
            None,
            self._on_name_lost,
        )
        # Never block start() forever if the bus is unreachable.
        GLib.timeout_add_seconds(4, lambda: (self._started.set(), False)[1])
        self._loop.run()
        self._ctx.pop_thread_default()

    def _on_name_lost(self, *_args):
        log.warning("MPRIS: could not acquire %s", BUS_NAME)
        self._started.set()

    def _on_bus_acquired(self, conn, _name):
        self._conn = conn
        for iface in self._node.interfaces:
            reg_id = conn.register_object(
                OBJECT_PATH,
                iface,
                self._on_method_call,
                self._on_get_property,
                self._on_set_property,
            )
            self._registration_ids.append(reg_id)
        log.info("MPRIS: acquired %s", BUS_NAME)
        self._started.set()

    def stop(self):
        if self._conn:
            for reg_id in self._registration_ids:
                self._conn.unregister_object(reg_id)
            self._registration_ids.clear()
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = 0
        if self._loop:
            self._loop.quit()
        self._conn = None
        self._thread = None

    # ------------------------------------------------------------------ incoming

    def _on_method_call(self, _conn, _sender, _path, interface, method, params, invocation):
        cb = self.callbacks
        try:
            if interface == "org.mpris.MediaPlayer2":
                if method == "Quit" and "quit" in cb:
                    cb["quit"]()
                elif method == "Raise" and "raise_" in cb:
                    cb["raise_"]()
            else:
                if method == "Seek" and "seek" in cb:
                    cb["seek"](params[0])
                elif method == "SetPosition" and "set_position" in cb:
                    cb["set_position"](params[1])
                elif method == "OpenUri" and "open_uri" in cb:
                    cb["open_uri"](params[0])
                else:
                    name = {
                        "Play": "play",
                        "Pause": "pause",
                        "PlayPause": "play_pause",
                        "Next": "next",
                        "Previous": "previous",
                        "Stop": "stop",
                    }.get(method)
                    if name and name in cb:
                        cb[name]()
            invocation.return_value(None)
        except Exception as exc:
            log.exception("MPRIS method %s failed", method)
            invocation.return_dbus_error("org.refrain.Error", str(exc))

    def _on_get_property(self, _conn, _sender, _path, interface, name):
        if interface == "org.mpris.MediaPlayer2":
            values = {
                "CanQuit": ("b", True),
                "CanRaise": ("b", "raise_" in self.callbacks),
                "HasTrackList": ("b", False),
                "Identity": ("s", "Refrain"),
                "SupportedUriSchemes": ("as", ["file"]),
                "SupportedMimeTypes": (
                    "as",
                    [
                        "audio/mpeg",
                        "audio/mp4",
                        "audio/flac",
                        "audio/ogg",
                        "audio/opus",
                        "audio/x-wav",
                    ],
                ),
            }
            type_string, value = values[name]
            return GLib.Variant(type_string, value)
        if name == "PlaybackStatus":
            return GLib.Variant("s", self.playback_status)
        if name == "LoopStatus":
            return GLib.Variant("s", self.loop_status)
        if name == "Rate":
            return GLib.Variant("d", 1.0)
        if name == "Shuffle":
            return GLib.Variant("b", self.shuffle)
        if name == "Metadata":
            return GLib.Variant("a{sv}", self.metadata)
        if name == "Volume":
            return GLib.Variant("d", self.volume)
        if name == "Position":
            get_position = self.callbacks.get("get_position", lambda: 0)
            return GLib.Variant("x", int(get_position()))
        if name in ("MinimumRate", "MaximumRate"):
            return GLib.Variant("d", 1.0)
        return GLib.Variant("b", True)  # Can* flags

    def _on_set_property(self, _conn, _sender, _path, _interface, name, value):
        if name == "Volume":
            self.volume = float(value.unpack())
            if "set_volume" in self.callbacks:
                self.callbacks["set_volume"](self.volume)
            return True
        if name == "Shuffle":
            self.shuffle = bool(value.unpack())
            if "set_shuffle" in self.callbacks:
                self.callbacks["set_shuffle"](self.shuffle)
            return True
        return False

    # ------------------------------------------------------------------ outgoing

    def _emit_properties_changed(self, interface, changed):
        if not self._conn:
            return

        def emit():
            if self._conn:
                self._conn.emit_signal(
                    None,
                    OBJECT_PATH,
                    "org.freedesktop.DBus.Properties",
                    "PropertiesChanged",
                    GLib.Variant("(sa{sv}as)", (interface, changed, [])),
                )

        if self._loop:
            source = GLib.idle_source_new()
            source.set_callback(lambda *_args: (emit(), False)[1])
            source.attach(self._ctx)

    def update_playback_status(self, status):
        self.playback_status = status
        self._emit_properties_changed(
            "org.mpris.MediaPlayer2.Player", {"PlaybackStatus": GLib.Variant("s", status)}
        )

    def update_volume(self, volume):
        self.volume = float(volume)
        self._emit_properties_changed(
            "org.mpris.MediaPlayer2.Player", {"Volume": GLib.Variant("d", self.volume)}
        )

    def update_shuffle(self, shuffle):
        self.shuffle = bool(shuffle)
        self._emit_properties_changed(
            "org.mpris.MediaPlayer2.Player", {"Shuffle": GLib.Variant("b", self.shuffle)}
        )

    def update_loop_status(self, loop_status):
        self.loop_status = loop_status
        self._emit_properties_changed(
            "org.mpris.MediaPlayer2.Player", {"LoopStatus": GLib.Variant("s", loop_status)}
        )

    def update_metadata(self, track_id, tags, path):
        """Publish track metadata from a :class:`refrain.tags.Tags`-like object."""
        from pathlib import Path

        metadata = {
            "mpris:trackid": GLib.Variant("o", f"/org/mpris/MediaPlayer2/track/{track_id}"),
            "mpris:length": GLib.Variant("x", int(tags.duration * 1_000_000)),
            "xesam:url": GLib.Variant("s", Path(path).as_uri()),
            "xesam:title": GLib.Variant("s", tags.title),
            "xesam:artist": GLib.Variant("as", [tags.artist] if tags.artist else []),
            "xesam:album": GLib.Variant("s", tags.album),
            "xesam:albumArtist": GLib.Variant(
                "as", [tags.album_artist] if tags.album_artist else []
            ),
            "xesam:genre": GLib.Variant("as", [tags.genre] if tags.genre else []),
        }
        self._publish_metadata(metadata)

    def clear_metadata(self):
        if self.metadata:
            self._publish_metadata({})

    def _publish_metadata(self, metadata):
        self.metadata = metadata
        self._emit_properties_changed(
            "org.mpris.MediaPlayer2.Player", {"Metadata": GLib.Variant("a{sv}", metadata)}
        )

    def emit_seeked(self, position_us):
        if not self._conn:
            return
        self._conn.emit_signal(
            None,
            OBJECT_PATH,
            "org.mpris.MediaPlayer2.Player",
            "Seeked",
            GLib.Variant("(x)", (int(position_us),)),
        )
