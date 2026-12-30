"""Shared fixtures: real audio files generated with ffmpeg (no fixtures in repo)."""

import os
import shutil
import subprocess

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

FFMPEG = shutil.which("ffmpeg")

requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not installed")


def make_audio(path, seconds=1.0, freq=440, bitrate=None):
    """Generate a real audio file of the type implied by *path*'s suffix."""
    path.parent.mkdir(parents=True, exist_ok=True)
    codec = {
        ".mp3": ["-codec:a", "libmp3lame"],
        ".m4a": ["-codec:a", "aac"],
        ".flac": ["-codec:a", "flac"],
        ".ogg": ["-codec:a", "libvorbis"],
        ".opus": ["-codec:a", "libopus"],
        ".wav": ["-codec:a", "pcm_s16le"],
    }.get(path.suffix, [])
    subprocess.run(
        [
            FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration={seconds}",
            *codec,
            *(["-b:a", bitrate] if bitrate else []),
            str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture
def audio_file(tmp_path):
    return make_audio(tmp_path / "tone.flac")
