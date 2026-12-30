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
        self.library = SimpleNamespace(get=lambda track_id: object())
        self.mpris = SimpleNamespace(playback_status="Stopped", clear_metadata=lambda: None)
        self._pending_announcements = {}
        self._ready_announcements = {}
        self._synthesis_backlog = []
        self._synthesis_active = False
        self._synthesis_process = None
        self._synthesis_jobs = None
        self._synthesis_results = None
        self._synthesis_notifier = None
        self._synthesis_generation = 0
        self._track_synthesis_generations = {}
        self._deferred_track = None
        self._announcement_backlog = []
        self._announcement_active = False
        self._announcement_speaking = False
        self._announcement_items = []
        self._duck_amount = 0.0
        self._dj_preferences = {"voice_volume": 75, "duck_volume": 25}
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
        self.begun = []
        self.messages = []

    def _update_favorite_button(self):
        MainWindow._update_favorite_button(self)

    def _start_next_queued_announcement(self):
        self.starts += 1

    def _prepare_next_announcement(self):
        pass

    def _announcement_ramp_seconds(self, duration):
        return MainWindow._announcement_ramp_seconds(duration)

    def _next_sequential_track(self):
        return MainWindow._next_sequential_track(self)

    def _synthesize_announcements(self, items, transition, prequeue=False):
        MainWindow._synthesize_announcements(self, items, transition, prequeue)

    def _maybe_start_transition(self, position):
        MainWindow._maybe_start_transition(self, position)

    def _track_synthesis_pending(self, track_id):
        return MainWindow._track_synthesis_pending(self, track_id)

    def _start_submitted_synthesis(self, item=None):
        MainWindow._start_submitted_synthesis(self, item)

    def _queued_announcement_items(self):
        return MainWindow._queued_announcement_items(self)

    def _complete_synthesis_item(self, completed):
        MainWindow._complete_synthesis_item(self, completed)

    def _defer_track_start(self, track):
        return MainWindow._defer_track_start(self, track)

    def _start_deferred_track(self):
        MainWindow._start_deferred_track(self)

    def _begin_announcement(self, items, already_ducked=False):
        self.begun.append(items)

    def _show_status(self, message, timeout=0):
        self.messages.append(message)

    def statusBar(self):
        return SimpleNamespace(showMessage=self.messages.append)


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

    def _ramp_duck(self, target, duration, callback=None):
        self.ramps.append((self._duck_amount, target, duration))
        self._duck_amount = target
        if callback:
            self.ramp_callbacks.append(callback)


def item(track_id, text):
    return {"track_id": track_id, "text": text}


def ready(track_id, duration=1.0):
    return {"track_id": track_id, "wav": f"/tmp/{track_id}.wav", "duration": duration}


def test_track_start_consumes_only_that_tracks_announcements():
    window = DummyWindow()
    window._ready_announcements[5] = [ready(5), ready(5)]
    window._ready_announcements[6] = [ready(6)]

    MainWindow._trigger_queued_announcements(window, SimpleNamespace(id=5))

    assert len(window.begun[0]) == 2
    assert 5 not in window._ready_announcements
    assert len(window._ready_announcements[6]) == 1

    MainWindow._trigger_queued_announcements(window, SimpleNamespace(id=5))
    assert len(window.begun) == 1


def test_clear_announcements_by_track_and_all():
    window = DummyWindow()
    window._pending_announcements = {5: [item(5, "pending")], 6: [item(6, "other")]}
    window._announcement_backlog = [item(5, "waiting"), item(6, "other")]
    window._synthesis_backlog = [item(5, "queued"), item(6, "other")]
    window._ready_announcements = {5: [ready(5)], 6: [ready(6)]}
    window._prepared_transition = {"track_id": 5, "items": [ready(5)], "duration": 1.0}

    assert MainWindow._clear_queued_announcements(window, 5) == 4
    assert list(window._pending_announcements) == [6]
    assert [entry["track_id"] for entry in window._announcement_backlog] == [6]
    assert [entry["track_id"] for entry in window._synthesis_backlog] == [6]
    assert list(window._ready_announcements) == [6]
    assert window._prepared_transition is None

    window._prepared_transition = {"track_id": 6, "items": [ready(6)], "duration": 1.0}
    assert MainWindow._clear_queued_announcements(window) == 4
    assert window._pending_announcements == {}
    assert window._ready_announcements == {}
    assert window._synthesis_backlog == []
    assert window._announcement_backlog == []
    assert window._prepared_transition is None


def test_immediate_announcement_uses_u_shaped_volume_envelope(monkeypatch):
    callbacks = []
    played = []
    monkeypatch.setattr(main_window, "play_wav", lambda wav, volume: played.append((wav, volume)))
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
    assert window.ramps[-1] == (0.0, 1.0, 1.0)
    assert played == []

    window.ramp_callbacks.pop()()
    assert played == [("/tmp/announcement.wav", 75)]
    callbacks.pop()()
    assert window.ramps[-1] == (1.0, 0.0, 1.0)

    window.ramp_callbacks.pop()()
    assert window.volume.value() == 100
    assert not window._announcement_active


def test_submissions_store_generated_wavs_for_playback():
    window = DummyWindow()
    submitted = []
    window._start_submitted_synthesis = submitted.append

    MainWindow._on_control_command(
        window, {"action": "queue_announcement", "track_id": 2, "text": "next"}
    )
    MainWindow._on_control_command(
        window, {"action": "queue_announcement", "track_id": 2, "text": "later"}
    )
    assert len(submitted) == 2
    assert len(window._synthesis_backlog) == 2

    status = MainWindow._on_control_command(window, {"action": "announcement_status"})
    assert status["pending_count"] == 2
    assert status["queued_track_ids"] == [2]
    assert status["preparing"]
    assert submitted[0]["token"] != submitted[1]["token"]

    for index, item in enumerate(submitted):
        MainWindow._on_announcement_ready(
            window,
            {
                "items": [ready(2, 4.0)],
                "track_id": 2,
                "transition": False,
                "prequeue": item["token"],
            },
        )

        assert len(window._pending_announcements.get(2, [])) == 1 - index

    assert len(window._ready_announcements[2]) == 2
    assert window._synthesis_backlog == []
    assert window._pending_announcements == {}

    first = SimpleNamespace(id=1, path="/first")
    second = SimpleNamespace(id=2, path="/second")
    window._current = first
    window._queue = [first, second]
    window._queue_index = lambda: 0
    window._prepare_next_announcement = lambda: MainWindow._prepare_next_announcement(window)
    window._prepare_next_announcement()
    assert window._prepared_transition["track_id"] == 2
    assert window._prepared_transition["duration"] == 8.0


def test_first_track_waits_for_submitted_announcement():
    window = DummyWindow()
    track = SimpleNamespace(id=5, path="/song.mp3")
    window._pending_announcements[5] = [item(5, "intro")]
    window._record_play = lambda: None
    window.scrobbler = SimpleNamespace(track_stopped=lambda: None)
    played = []
    window.player = SimpleNamespace(play=played.append)

    MainWindow.play_track(window, track, queue=[track])

    assert played == []
    assert window._deferred_track is track
    assert window.messages == ["Preparing DJ announcement before playback…"]

    started = []
    window.play_track = started.append
    MainWindow._start_deferred_track(window)
    assert started == [track]


def test_transition_ramp_starts_near_track_end_and_speaks_low(monkeypatch):
    callbacks = []
    played = []
    monkeypatch.setattr(main_window, "play_wav", lambda wav, volume: played.append((wav, volume)))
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
    assert window._duck_amount == 1.0

    MainWindow._begin_announcement(window, window._transition["items"], already_ducked=True)
    assert played == [("/tmp/2.wav", 75)]
    callbacks.pop()()
    assert window.ramps[-1] == (1.0, 0.0, 1.0)
