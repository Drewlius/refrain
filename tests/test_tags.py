"""Tag reading and atomic-write tests across all supported formats."""

import hashlib

import pytest
from conftest import make_audio, requires_ffmpeg

from refrain.tags import Tags, read_tags, write_tags

NEW_TAGS = Tags(
    title="Test Title",
    artist="Test Artist",
    album="Test Album",
    album_artist="Various",
    genre="Electronic",
    year="2024",
    track="3/12",
)


@requires_ffmpeg
@pytest.mark.parametrize("suffix", [".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav"])
def test_tag_roundtrip(tmp_path, suffix):
    path = make_audio(tmp_path / f"song{suffix}")
    original = read_tags(path)
    assert original.duration > 0

    write_tags(path, NEW_TAGS)
    result = read_tags(path)
    for field, expected in NEW_TAGS.editable().items():
        assert getattr(result, field) == expected, f"{suffix} {field}"
    assert result.duration == pytest.approx(original.duration, abs=0.2)


@requires_ffmpeg
def test_write_is_atomic_and_cleans_up(tmp_path):
    path = make_audio(tmp_path / "song.flac")
    write_tags(path, NEW_TAGS)
    assert list(tmp_path.iterdir()) == [path]


@requires_ffmpeg
def test_failed_write_leaves_original_untouched(tmp_path, monkeypatch):
    import mutagen

    path = make_audio(tmp_path / "song.flac")
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    class BrokenFile:
        def __call__(self, *_args, **_kwargs):
            raise RuntimeError("simulated failure")

    monkeypatch.setattr(mutagen, "File", BrokenFile())
    with pytest.raises(RuntimeError):
        write_tags(path, NEW_TAGS)

    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert list(tmp_path.iterdir()) == [path]


@requires_ffmpeg
def test_untagged_file_falls_back_to_filename(tmp_path):
    path = make_audio(tmp_path / "My Song.flac")
    tags = read_tags(path)
    assert tags.title == "My Song"


@requires_ffmpeg
def test_tagless_m4a_can_be_edited(tmp_path):
    from mutagen.mp4 import MP4

    from refrain.tags import apply_tags

    path = make_audio(tmp_path / "bare.m4a")
    audio = MP4(str(path))
    audio.tags = None  # files with no tag atom report None
    apply_tags(audio, NEW_TAGS)
    assert audio.tags["\xa9nam"] == ["Test Title"]
    assert audio.tags["\xa9ART"] == ["Test Artist"]


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        write_tags(tmp_path / "nope.mp3", NEW_TAGS)
