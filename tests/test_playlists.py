"""Playlist database tests."""

import pytest
from conftest import make_audio, requires_ffmpeg

from refrain.library import Library
from refrain.tags import Tags


@pytest.fixture
def lib_with_tracks(tmp_path):
    music = tmp_path / "music"
    for name in ("a", "b", "c"):
        make_audio(music / f"{name}.flac")
    lib = Library(tmp_path / "library.db")
    lib.scan([music])
    return lib


@requires_ffmpeg
def test_playlist_crud(lib_with_tracks):
    lib = lib_with_tracks
    tracks = lib.tracks()
    pid = lib.create_playlist("Favourites")
    assert lib.playlists() == [{"id": pid, "name": "Favourites", "count": 0}]

    lib.add_to_playlist(pid, [tracks[2].id, tracks[0].id, tracks[1].id])
    assert [t.id for t in lib.playlist_tracks(pid)] == [
        tracks[2].id,
        tracks[0].id,
        tracks[1].id,
    ]
    assert lib.playlists()[0]["count"] == 3

    # Duplicates are ignored.
    lib.add_to_playlist(pid, [tracks[0].id])
    assert len(lib.playlist_tracks(pid)) == 3

    lib.remove_from_playlist(pid, [tracks[0].id])
    assert len(lib.playlist_tracks(pid)) == 2

    lib.rename_playlist(pid, "Best")
    assert lib.playlists()[0]["name"] == "Best"

    lib.delete_playlist(pid)
    assert lib.playlists() == []


def test_favorites_persist_without_a_playlist(tmp_path):
    lib = Library(tmp_path / "library.db")
    lib._upsert("/music/a.mp3", Tags(title="A", artist="Artist"), 1.0, 100)
    lib._upsert("/music/b.mp3", Tags(title="B", artist="Artist"), 1.0, 100)
    tracks = lib.tracks()

    assert lib.add_favorite(tracks[0].id)
    assert not lib.add_favorite(tracks[0].id)
    assert lib.is_favorite(tracks[0].id)
    assert [track.id for track in lib.favorite_tracks()] == [tracks[0].id]
    assert lib.playlists() == []

    assert lib.remove_favorite(tracks[0].id)
    assert lib.favorite_tracks() == []
    lib.close()

    reopened = Library(tmp_path / "library.db")
    reopened.add_favorite(tracks[1].id)
    reopened.close()
    reopened = Library(tmp_path / "library.db")
    assert [track.id for track in reopened.favorite_tracks()] == [tracks[1].id]
    reopened.close()


@requires_ffmpeg
def test_empty_name_rejected(lib_with_tracks):
    with pytest.raises(ValueError):
        lib_with_tracks.create_playlist("   ")


@requires_ffmpeg
def test_deleted_track_leaves_playlist(lib_with_tracks):
    lib = lib_with_tracks
    tracks = lib.tracks()
    pid = lib.create_playlist("P")
    lib.add_to_playlist(pid, [t.id for t in tracks])
    from pathlib import Path

    Path(tracks[0].path).unlink()
    lib.scan(lib.sources())
    assert len(lib.playlist_tracks(pid)) == len(tracks) - 1
