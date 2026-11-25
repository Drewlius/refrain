"""Library database and scanner tests."""

import os
from pathlib import Path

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
