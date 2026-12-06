"""Isolated TTS worker batch tests."""

import queue

from refrain.tts_worker import serve


class Results:
    def __init__(self):
        self.items = []
        self.closed = False

    def send(self, value):
        self.items.append(value)

    def close(self):
        self.closed = True


def test_worker_generates_batch_then_exits_when_idle():
    jobs = queue.Queue()
    jobs.put({"track_id": 1, "text": "first", "token": (0, 0)})
    jobs.put({"track_id": 2, "text": "second", "token": (0, 0)})
    results = Results()
    synthesized = []

    def synthesize(text):
        synthesized.append(text)
        return "reverb", f"/tmp/{text}.wav", 1.0

    serve(jobs, results, idle_seconds=0.01, synthesizer=synthesize)

    assert synthesized == ["first", "second"]
    assert [item["wav"] for item in results.items[:2]] == [
        "/tmp/first.wav",
        "/tmp/second.wav",
    ]
    assert results.items[-1] == {"worker_done": True}
    assert results.closed
