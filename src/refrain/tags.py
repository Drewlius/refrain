"""Tag reading and safe tag writing.

Writes are atomic: the file is copied to a temporary sibling, tags are edited
on the copy, the copy is verified by re-reading it, and only then is the
original replaced with :func:`os.replace`.  A crash at any point before the
final rename leaves the original file untouched.
"""

import os
import shutil
import tempfile
from pathlib import Path

import mutagen
from mutagen.flac import FLAC
from mutagen.id3 import TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

SUPPORTED_EXTENSIONS = {
    ".mp3",
    ".m4a",
    ".mp4",
    ".aac",
    ".flac",
    ".ogg",
    ".oga",
    ".opus",
    ".wav",
}


class Tags:
    EDITABLE_FIELDS = ("title", "artist", "album", "album_artist", "genre", "year", "track")

    def __init__(
        self,
        title="",
        artist="",
        album="",
        album_artist="",
        genre="",
        year="",
        track="",
        duration=0.0,
        bitrate=0,
        sample_rate=0,
        bits_per_sample=0,
    ):
        self.title = title
        self.artist = artist
        self.album = album
        self.album_artist = album_artist
        self.genre = genre
        self.year = year
        self.track = track  # "3" or "3/12"
        self.duration = duration  # seconds, read-only (from the audio stream)
        self.bitrate = bitrate  # bits per second, read-only
        self.sample_rate = sample_rate  # samples per second, read-only
        self.bits_per_sample = bits_per_sample  # read-only

    def editable(self):
        return {name: getattr(self, name) for name in self.EDITABLE_FIELDS}


def _first(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else ""
    return str(value)


def read_tags(path):
    """Read tags from any supported file. Never modifies the file."""
    path = Path(path)
    audio = mutagen.File(str(path))
    if audio is None:
        raise ValueError(f"Unrecognised audio file: {path}")
    tags = Tags()
    if audio.info is not None:
        tags.duration = float(getattr(audio.info, "length", 0.0) or 0.0)
        tags.bitrate = int(getattr(audio.info, "bitrate", 0) or 0)
        tags.sample_rate = int(getattr(audio.info, "sample_rate", 0) or 0)
        tags.bits_per_sample = int(getattr(audio.info, "bits_per_sample", 0) or 0)
    if audio.tags is None:
        if not tags.title:
            tags.title = path.stem
        return tags

    t = audio.tags
    if isinstance(audio, MP4):
        tags.title = _first(t.get("\xa9nam"))
        tags.artist = _first(t.get("\xa9ART"))
        tags.album = _first(t.get("\xa9alb"))
        tags.album_artist = _first(t.get("aART"))
        tags.genre = _first(t.get("\xa9gen"))
        tags.year = _first(t.get("\xa9day"))
        trkn = t.get("trkn")
        if trkn:
            number, total = trkn[0]
            tags.track = f"{number}/{total}" if total else str(number)
    elif isinstance(audio, (MP3, WAVE)):
        tags.title = _first(t.get("TIT2"))
        tags.artist = _first(t.get("TPE1"))
        tags.album = _first(t.get("TALB"))
        tags.album_artist = _first(t.get("TPE2"))
        tags.genre = _first(t.get("TCON"))
        tags.year = _first(t.get("TDRC"))
        tags.track = _first(t.get("TRCK"))
    else:  # FLAC, Ogg Vorbis, Ogg Opus — Vorbis comments
        tags.title = _first(t.get("title"))
        tags.artist = _first(t.get("artist"))
        tags.album = _first(t.get("album"))
        tags.album_artist = _first(t.get("albumartist"))
        tags.genre = _first(t.get("genre"))
        tags.year = _first(t.get("date")) or _first(t.get("year"))
        number = _first(t.get("tracknumber"))
        total = _first(t.get("tracktotal")) or _first(t.get("totaltracks"))
        if number:
            tags.track = f"{number}/{total}" if total else number

    if not tags.title:
        tags.title = path.stem
    return tags


def read_cover(path):
    """Return embedded cover-art bytes, or None. Read-only."""
    import base64

    try:
        audio = mutagen.File(str(path))
    except Exception:
        return None
    if audio is None:
        return None
    try:
        if isinstance(audio, MP4):
            covers = (audio.tags or {}).get("covr")
            return bytes(covers[0]) if covers else None
        if isinstance(audio, FLAC):
            return audio.pictures[0].data if audio.pictures else None
        if isinstance(audio, (OggVorbis, OggOpus)):
            blocks = (audio.tags or {}).get("metadata_block_picture")
            if blocks:
                from mutagen.flac import Picture

                return Picture(base64.b64decode(blocks[0])).data
            return None
        # MP3 / WAV: first APIC frame
        for frame in (audio.tags or {}).values():
            if getattr(frame, "FrameID", "") == "APIC":
                return frame.data
    except Exception:
        return None
    return None


def _write_mp4(audio, tags):
    if audio.tags is None:
        audio.add_tags()
    t = audio.tags
    t["\xa9nam"] = [tags.title]
    t["\xa9ART"] = [tags.artist]
    t["\xa9alb"] = [tags.album]
    t["aART"] = [tags.album_artist]
    t["\xa9gen"] = [tags.genre]
    t["\xa9day"] = [tags.year]
    number, _, total = tags.track.partition("/")
    t["trkn"] = [(int(number or 0), int(total or 0))]


def _write_id3(audio, tags):
    if audio.tags is None:
        # add_tags() creates the right ID3 flavour (plain ID3 for MP3,
        # _WaveID3 for WAV, which must live inside the RIFF container).
        audio.add_tags()
    t = audio.tags
    t.setall("TIT2", [TIT2(encoding=3, text=tags.title)])
    t.setall("TPE1", [TPE1(encoding=3, text=tags.artist)])
    t.setall("TALB", [TALB(encoding=3, text=tags.album)])
    t.setall("TPE2", [TPE2(encoding=3, text=tags.album_artist)])
    t.setall("TCON", [TCON(encoding=3, text=tags.genre)])
    t.setall("TDRC", [TDRC(encoding=3, text=tags.year)])
    t.setall("TRCK", [TRCK(encoding=3, text=tags.track)])


def _write_vorbis(audio, tags):
    if audio.tags is None:
        audio.add_tags()
    t = audio.tags
    t["title"] = [tags.title]
    t["artist"] = [tags.artist]
    t["album"] = [tags.album]
    t["albumartist"] = [tags.album_artist]
    t["genre"] = [tags.genre]
    t["date"] = [tags.year]
    number, _, total = tags.track.partition("/")
    t["tracknumber"] = [number or "0"]
    for key in ("tracktotal", "totaltracks"):
        if total:
            t[key] = [total]
        elif key in t:
            del t[key]


def apply_tags(audio, tags):
    """Write tag values into an open mutagen file object (not yet saved)."""
    if isinstance(audio, MP4):
        _write_mp4(audio, tags)
    elif isinstance(audio, (MP3, WAVE)):
        _write_id3(audio, tags)
    elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
        _write_vorbis(audio, tags)
    else:
        raise TypeError(f"Unsupported file type for tag editing: {type(audio).__name__}")


def write_tags(path, tags):
    """Atomically write tags to *path*.

    The original file is only replaced after the edited copy has been saved
    and verified.  File permissions are preserved.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)

    # Keep the original suffix: mutagen identifies some formats (e.g. WAV) by extension.
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=path.suffix, dir=path.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copy2(path, tmp)
        audio = mutagen.File(str(tmp))
        if audio is None:
            raise ValueError(f"Unrecognised audio file: {path}")
        apply_tags(audio, tags)
        audio.save()

        # Verify the copy before touching the original.
        check = read_tags(tmp)
        for name, expected in tags.editable().items():
            actual = getattr(check, name)
            if expected and actual != expected:
                raise ValueError(
                    f"Tag verification failed for {name!r}: wrote {expected!r}, read {actual!r}"
                )

        # Flush the edited copy to disk before the rename, then flush the
        # directory entry, so a crash cannot lose or corrupt the file.
        fd = os.open(tmp, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if tmp.exists():
            tmp.unlink()
