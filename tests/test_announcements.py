"""Native DJ announcement preparation and volume envelope tests."""

from types import SimpleNamespace

from refrain.ui import main_window
from refrain.ui.main_window import MainWindow


class Volume:
    def __init__(self):
        self.current = 100

    def value(self):
        return self.current

    def setValue(self, value):
        self.current = value


class DummyWindow:
    def __init__(self):
        self._pending_announcements = {}
        self._announcement_backlog = []
        self._announcement_active = False
        self._announcement_speaking = False
        self._announcement_items = []
        self._announcement_restore_volume = None
        self._announcement_ramp_duration = 0.75
        self._announcement_timeline = None
        self._prepared_transition = None
        self._preparing_track_id = None
        self._transition = None
        self._current = None
        self._queue = []
        self._shuffle = False
        self._repeat = "None"
        self.volume = Volume()
        self.player = SimpleNamespace(position=0.0, duration=10.0)
        self.starts = 0

    def _start_next_queued_announcement(self):
        self.starts += 1

    def _prepare_next_announcement(self):
        pass

    def _announcement_ramp_seconds(self, duration):
        return MainWindow._announcement_ramp_seconds(duration)

    def _next_sequential_track(self):
        return MainWindow._next_sequential_track(self)

    def _synthesize_announcements(self, items, transition):
        MainWindow._synthesize_announcements(self, items, transition)

    def _maybe_start_transition(self, position):
        MainWindow._maybe_start_transition(self, position)


class ReadyWindow(DummyWindow):
    def __init__(self):
        super().__init__()
        self.ramps = []
        self.ramp_callbacks = []

    def _start_next_queued_announcement(self):
        MainWindow._start_next_queued_announcement(self)

    def _begin_announcement(self, items, already_ducked=False):
        MainWindow._begin_announcement(self, items, already_ducked)

    def _speak_next_announcement(self):
        MainWindow._speak_next_announcement(self)

    def _finish_queued_announcement(self):
        MainWindow._finish_queued_announcement(self)

    def _complete_announcement(self):
        MainWindow._complete_announcement(self)

    def _trigger_queued_announcements(self, track):
        MainWindow._trigger_queued_announcements(self, track)

    def _ramp_volume(self, target, duration, callback=None):
        self.ramps.append((self.volume.value(), target, duration))
        self.volume.setValue(target)
        if callback:
            self.ramp_callbacks.append(callback)


def item(track_id, text):
    return {"track_id": track_id, "text": text}


def ready(track_id, duration=1.0):
    return {"track_id": track_id, "wav": f"/tmp/{track_id}.wav", "duration": duration}


def test_track_start_consumes_only_that_tracks_announcements():
    window = DummyWindow()
    window._pending_announcements[5] = [item(5, "first"), item(5, "second")]
    window._pending_announcements[6] = [item(6, "other")]

    MainWindow._trigger_queued_announcements(window, SimpleNamespace(id=5))

    assert [entry["text"] for entry in window._announcement_backlog] == ["first", "second"]
    assert 5 not in window._pending_announcements
    assert len(window._pending_announcements[6]) == 1
    assert window.starts == 1

    MainWindow._trigger_queued_announcements(window, SimpleNamespace(id=5))
    assert len(window._announcement_backlog) == 2
    assert window.starts == 1


def test_clear_announcements_by_track_and_all():
    window = DummyWindow()
    window._pending_announcements = {5: [item(5, "pending")], 6: [item(6, "other")]}
    window._announcement_backlog = [item(5, "waiting"), item(6, "other")]
    window._prepared_transition = {"track_id": 5, "items": [ready(5)], "duration": 1.0}

    MainWindow._clear_queued_announcements(window, 5)
    assert list(window._pending_announcements) == [6]
    assert [entry["track_id"] for entry in window._announcement_backlog] == [6]
    assert window._prepared_transition is None

    window._prepared_transition = {"track_id": 6, "items": [ready(6)], "duration": 1.0}
    MainWindow._clear_queued_announcements(window)
    assert window._pending_announcements == {}
    assert window._announcement_backlog == []
    assert window._prepared_transition is None


def test_immediate_announcement_uses_u_shaped_volume_envelope(monkeypatch):
    callbacks = []
    played = []
    monkeypatch.setattr(main_window, "play_wav", played.append)
    monkeypatch.setattr(
        main_window.QTimer,
        "singleShot",
        lambda milliseconds, callback: callbacks.append(callback),
    )
    window = ReadyWindow()

    MainWindow._on_control_command(
        window,
        {"action": "play_announcement", "wav": "/tmp/announcement.wav", "duration": 4.0},
    )
    assert window.ramps[-1] == (100, 25, 1.0)
    assert played == []

    window.ramp_callbacks.pop()()
    assert played == ["/tmp/announcement.wav"]
    callbacks.pop()()
    assert window.ramps[-1] == (25, 100, 1.0)

    window.ramp_callbacks.pop()()
    assert window.volume.value() == 100
    assert not window._announcement_active


def test_next_track_announcement_is_prepared_before_transition(monkeypatch):
    window = DummyWindow()
    first = SimpleNamespace(id=1, path="/first")
    second = SimpleNamespace(id=2, path="/second")
    window._current = first
    window._queue = [first, second]
    window._queue_index = lambda: 0
    window._pending_announcements[2] = [item(2, "next")]
    window._bridge = SimpleNamespace(
        announcement_ready=SimpleNamespace(
            emit=lambda payload: MainWindow._on_announcement_ready(window, payload)
        )
    )
    monkeypatch.setattr(
        main_window,
        "synthesize_announcement",
        lambda text: ("reverb", "/tmp/prepared.wav", 4.0),
    )

    class ImmediateThread:
        def __init__(self, target, args, daemon):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(main_window.threading, "Thread", ImmediateThread)
    MainWindow._prepare_next_announcement(window)

    assert window._prepared_transition["track_id"] == 2
    assert window._prepared_transition["duration"] == 4.0
    assert window._prepared_transition["items"][0]["wav"] == "/tmp/prepared.wav"
    assert window._pending_announcements == {}


def test_transition_ramp_starts_near_track_end_and_speaks_low(monkeypatch):
    callbacks = []
    played = []
    monkeypatch.setattr(main_window, "play_wav", played.append)
    monkeypatch.setattr(
        main_window.QTimer,
        "singleShot",
        lambda milliseconds, callback: callbacks.append(callback),
    )
    window = ReadyWindow()
    window._current = SimpleNamespace(id=1)
    window._prepared_transition = {"track_id": 2, "items": [ready(2, 4.0)], "duration": 4.0}

    MainWindow._maybe_start_transition(window, 5.0)
    assert window._transition is None
    MainWindow._maybe_start_transition(window, 9.0)
    assert window._transition["track_id"] == 2
    assert window.volume.value() == 25

    MainWindow._begin_announcement(window, window._transition["items"], already_ducked=True)
    assert played == ["/tmp/2.wav"]
    callbacks.pop()()
    assert window.ramps[-1] == (25, 100, 1.0)
