from refrain.eq import (
    BAND_FREQUENCIES,
    PRESETS,
    build_filter_chain,
    clamp_gain,
    clamp_preamp,
)


def test_flat_is_empty_chain():
    assert build_filter_chain(0.0, [0.0] * 10) == ""


def test_preamp_only():
    assert build_filter_chain(-6.0, [0.0] * 10) == "lavfi=[volume=-6.00dB]"


def test_bands_and_preamp():
    gains = [0.0] * 10
    gains[0] = 3.0
    gains[-1] = -2.5
    chain = build_filter_chain(1.5, gains)
    assert chain.startswith("lavfi=[volume=1.50dB,")
    assert "equalizer=f=31:width_type=o:width=1.0:g=3.00" in chain
    assert "equalizer=f=16000:width_type=o:width=1.0:g=-2.50" in chain
    assert chain.endswith("]")
    assert chain.count("equalizer") == 2


def test_wrong_band_count_rejected():
    try:
        build_filter_chain(0.0, [1.0, 2.0])
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_clamping():
    assert clamp_gain(99) == 12.0
    assert clamp_gain(-99) == -12.0
    assert clamp_preamp(-99) == -24.0
    assert clamp_preamp(99) == 12.0


def test_all_presets_valid():
    for name, gains in PRESETS.items():
        assert len(gains) == len(BAND_FREQUENCIES), name
        build_filter_chain(-3.0, gains)
