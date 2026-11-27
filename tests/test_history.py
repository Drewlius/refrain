"""Play history tests."""

from conftest import make_audio, requires_ffmpeg

from refrain.library import Library


@requires_ffmpeg
def test_record_and_count_plays(tmp_path):
    music = tmp_path / "music"
    for name in ("a", "b", "c"):
        make_audio(music / f"{name}.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    a, b, c = lib.tracks()

    lib.record_play(a.id, played_at=1000)
    lib.record_play(a.id, played_at=2000)
    lib.record_play(b.id, played_at=1500)

    counts = lib.play_counts()
    assert counts[a.id] == (2, 2000)
    assert counts[b.id] == (1, 1500)
    assert c.id not in counts

    top = lib.top_tracks()
    assert [row["track"].id for row in top] == [a.id, b.id]
    assert top[0]["play_count"] == 2
    assert top[0]["last_played"] == 2000

    recent = lib.recent_plays()
    assert [row["played_at"] for row in recent] == [2000, 1500, 1000]


@requires_ffmpeg
def test_plays_purge_with_track(tmp_path):
    music = tmp_path / "music"
    path = make_audio(music / "a.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    track = lib.tracks()[0]
    lib.record_play(track.id)
    path.unlink()
    lib.scan([music])
    assert lib.play_counts() == {}
    assert lib.top_tracks() == []
