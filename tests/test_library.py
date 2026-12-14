"""Library database and scanner tests."""

import os
from pathlib import Path

import pytest
from conftest import make_audio, requires_ffmpeg

from refrain.library import Library, iter_audio_files
from refrain.tags import Tags, read_tags, write_tags


def _tags(title, artist="Artist", album="Album"):
    return Tags(title=title, artist=artist, album=album, year="2020", track="1")


@requires_ffmpeg
def test_scan_indexes_and_does_not_copy(tmp_path):
    music = tmp_path / "music"
    make_audio(music / "a.flac")
    make_audio(music / "nested" / "b.flac")
    write_tags(music / "a.flac", _tags("Song A"))

    lib = Library(tmp_path / "library.db")
    before = {p: p.stat().st_size for p in music.rglob("*.flac")}

    added, updated = lib.scan([music])
    assert (added, updated) == (2, 0)
    tracks = lib.tracks()
    assert len(tracks) == 2
    titles = {t.title for t in tracks}
    assert "Song A" in titles
    # No copies made: the only files are the originals, contents unchanged.
    assert {p: p.stat().st_size for p in music.rglob("*.flac")} == before
    assert all(Path(t.path).is_absolute() for t in tracks)


@requires_ffmpeg
def test_scan_excludes_identical_metadata_duplicates(tmp_path):
    music = tmp_path / "music"
    first = make_audio(music / "a.flac")
    second = make_audio(music / "b.flac")
    write_tags(first, _tags("Same Song", artist="Same Artist", album="Same Album"))
    write_tags(second, _tags("Same Song", artist="Same Artist", album="Same Album"))
    lib = Library(tmp_path / "library.db")

    lib.scan([music])

    assert [Path(track.path).name for track in lib.tracks()] == ["a.flac"]

    write_tags(second, _tags("Different Song", artist="Same Artist", album="Same Album"))
    lib.scan([music])
    assert len(lib.tracks()) == 2


@requires_ffmpeg
@pytest.mark.parametrize("higher_quality_first", [False, True])
def test_scan_keeps_higher_bitrate_cross_format_duplicate(tmp_path, higher_quality_first):
    music = tmp_path / "music"
    lower_name = "z.m4a" if higher_quality_first else "a.m4a"
    higher_name = "a.mp3" if higher_quality_first else "z.mp3"
    lower = make_audio(music / lower_name, seconds=2.0, bitrate="64k")
    higher = make_audio(music / higher_name, seconds=2.25, bitrate="320k")
    tags = _tags("Same Song", artist="Same Artist", album="Same Album")
    write_tags(lower, tags)
    write_tags(higher, tags)
    assert read_tags(lower).duration != read_tags(higher).duration
    lib = Library(tmp_path / "library.db")

    lib.scan([music])

    assert [Path(track.path).name for track in lib.tracks()] == [higher_name]
    assert lower.exists()
    assert higher.exists()


@requires_ffmpeg
def test_scan_keeps_versions_with_substantially_different_durations(tmp_path):
    music = tmp_path / "music"
    short = make_audio(music / "a.m4a", seconds=2.0)
    long = make_audio(music / "z.mp3", seconds=5.0)
    tags = _tags("Same Song", artist="Same Artist", album="Same Album")
    write_tags(short, tags)
    write_tags(long, tags)
    lib = Library(tmp_path / "library.db")

    lib.scan([music])

    assert len(lib.tracks()) == 2


@requires_ffmpeg
def test_rescan_is_incremental(tmp_path):
    music = tmp_path / "music"
    path = make_audio(music / "a.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    added, updated = lib.scan([music])
    assert (added, updated) == (0, 0)

    # Changing the file bumps mtime -> re-read.
    write_tags(path, _tags("Renamed"))
    added, updated = lib.scan([music])
    assert (added, updated) == (0, 1)
    assert lib.tracks()[0].title == "Renamed"


@requires_ffmpeg
def test_scan_rejects_invalid_audio_and_prunes_it_after_becoming_invalid(tmp_path):
    music = tmp_path / "music"
    invalid = music / "invalid.mp3"
    music.mkdir(parents=True)
    invalid.write_bytes(b"ID3\x03\x00" + b"cover data without audio" * 20)
    lib = Library(tmp_path / "library.db")

    added, updated = lib.scan([music])
    assert (added, updated) == (0, 0)
    assert lib.tracks() == []

    valid = make_audio(music / "valid.flac")
    lib.scan([music])
    assert len(lib.tracks()) == 1
    valid.write_bytes(b"not audio")
    lib.scan([music])
    assert lib.tracks() == []


@requires_ffmpeg
def test_scan_progress_starts_at_zero_for_every_full_rescan(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    make_audio(first / "a.flac")
    make_audio(second / "b.flac")
    lib = Library(tmp_path / "library.db")

    for _ in range(2):
        progress = []
        lib.scan(
            [first, second],
            progress=lambda done, total, path, events=progress: events.append((done, total)),
        )
        assert progress == [(0, 2), (1, 2), (2, 2)]


@requires_ffmpeg
def test_deleted_files_are_pruned(tmp_path):
    music = tmp_path / "music"
    a = make_audio(music / "a.flac")
    make_audio(music / "b.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    assert len(lib.tracks()) == 2
    a.unlink()
    lib.scan([music])
    assert len(lib.tracks()) == 1


@requires_ffmpeg
def test_search(tmp_path):
    music = tmp_path / "music"
    make_audio(music / "a.flac")
    make_audio(music / "b.flac")
    write_tags(music / "a.flac", _tags("Hello World", artist="Someone"))
    write_tags(music / "b.flac", _tags("Other", artist="Nobody"))
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    assert len(lib.tracks("hello")) == 1
    assert len(lib.tracks("nobody")) == 1
    assert len(lib.tracks("")) == 2


@requires_ffmpeg
def test_update_tags_refreshes_cache(tmp_path):
    music = tmp_path / "music"
    path = make_audio(music / "a.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    track = lib.tracks()[0]
    tags = read_tags(path)
    tags.title = "Updated"
    write_tags(path, tags)
    lib.update_tags(track.id, tags)
    assert lib.get(track.id).title == "Updated"


def test_iter_audio_files_filters_extensions(tmp_path):
    (tmp_path / "x.mp3").write_bytes(b"x")
    (tmp_path / "y.txt").write_bytes(b"x")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "z.mp3").write_bytes(b"x")
    found = [p.name for p in iter_audio_files([tmp_path])]
    assert found == ["x.mp3"]


def test_sources_roundtrip(tmp_path):
    lib = Library(tmp_path / "library.db")
    lib.add_source(tmp_path)
    lib.add_source(tmp_path)
    assert lib.sources() == [str(tmp_path.resolve())]
    assert os.path.exists(tmp_path / "library.db")


def test_iter_audio_files_skips_cover_images(tmp_path):
    (tmp_path / "cover.jpg").write_bytes(b"image")
    (tmp_path / "folder.png").write_bytes(b"image")
    (tmp_path / "album.webp").write_bytes(b"image")
    (tmp_path / "song.mp3").write_bytes(b"audio")
    assert [p.name for p in iter_audio_files([tmp_path])] == ["song.mp3"]


@requires_ffmpeg
def test_scan_skips_image_with_audio_extension(tmp_path):
    music = tmp_path / "music"
    make_audio(music / "song.flac")
    (music / "cover.mp3").write_bytes(b"\xff\xd8\xff\xe0" + b"not really audio")

    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    assert [t.title for t in lib.tracks()] == ["song"]


@requires_ffmpeg
def test_remove_tracks_preserves_files_and_cleans_related_rows(tmp_path):
    music = tmp_path / "music"
    path = make_audio(music / "song.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    track = lib.tracks()[0]
    playlist_id = lib.create_playlist("Favourites")
    lib.add_to_playlist(playlist_id, [track.id])
    lib.record_play(track.id)

    lib.remove_tracks([track.id])

    assert lib.tracks() == []
    assert lib.playlist_tracks(playlist_id) == []
    assert lib.play_counts() == {}
    assert path.exists()

    # Ordinary removal allows a later rescan to import the file again.
    lib.scan([music])
    track = lib.tracks()[0]
    lib.remove_tracks([track.id], prevent_reimport=True)
    lib.scan([music])
    assert lib.tracks() == []
    assert path.exists()
