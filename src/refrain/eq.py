"""Equaliser filter-chain construction (pure functions, easily testable).

The chain is handed to mpv's ``af`` option and runs inside ffmpeg's lavfi:
a preamp ``volume`` stage followed by one peaking ``equalizer`` per band.
"""

BAND_FREQUENCIES = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
BAND_LABELS = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
MIN_GAIN_DB = -12.0
MAX_GAIN_DB = 12.0
MIN_PREAMP_DB = -24.0
MAX_PREAMP_DB = 12.0

PRESETS = {
    "Flat": [0.0] * 10,
    "Bass Boost": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "Treble Boost": [0, 0, 0, 0, 0, 0, 2, 4, 5, 6],
    "Rock": [4, 3, 1, 0, -1, -1, 1, 3, 4, 4],
    "Pop": [-1, 0, 2, 4, 4, 2, 0, -1, -1, 0],
    "Jazz": [3, 2, 0, 1, -1, -1, 0, 1, 2, 3],
    "Classical": [4, 3, 0, 0, 0, 0, -2, -2, 0, 3],
    "Electronic": [5, 4, 1, 0, -2, 0, 1, 2, 4, 5],
    "Vocal": [-2, -1, 0, 2, 4, 4, 3, 1, 0, -1],
    "Loudness": [5, 4, 0, 0, -1, 0, -1, 0, 3, 4],
}


def clamp_gain(value):
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, float(value)))


def clamp_preamp(value):
    return max(MIN_PREAMP_DB, min(MAX_PREAMP_DB, float(value)))


def build_filter_chain(preamp_db=0.0, gains=None):
    """Return an mpv ``af`` string for the given preamp and 10 band gains.

    Flat bands are omitted.  An empty string means "no filtering" (flat EQ
    and unity preamp), which lets mpv bypass the chain entirely.
    """
    gains = list(gains or [])
    if len(gains) != len(BAND_FREQUENCIES):
        raise ValueError(f"Expected {len(BAND_FREQUENCIES)} band gains, got {len(gains)}")

    filters = []
    preamp = clamp_preamp(preamp_db)
    if abs(preamp) > 1e-9:
        filters.append(f"volume={preamp:.2f}dB")
    for freq, gain in zip(BAND_FREQUENCIES, gains, strict=True):
        gain = clamp_gain(gain)
        if abs(gain) > 1e-9:
            filters.append(f"equalizer=f={freq}:width_type=o:width=1.0:g={gain:.2f}")
    if not filters:
        return ""
    return "lavfi=[" + ",".join(filters) + "]"
