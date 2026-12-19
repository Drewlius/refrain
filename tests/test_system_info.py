"""Hardware detection and Reverb quality tier tests."""

from refrain import system_info


def test_recommended_quality_tiers():
    assert system_info.recommended_quality(12) == "fp32"
    assert system_info.recommended_quality(11.9) == "fp16"
    assert system_info.recommended_quality(8) == "fp16"
    assert system_info.recommended_quality(7.9) == "int8"
    assert system_info.recommended_quality(0) == "int8"


def test_detect_gpu_reads_amd_from_sysfs(monkeypatch, tmp_path):
    device = tmp_path / "card0" / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x1002\n")
    (device / "mem_info_vram_total").write_text(str(8 * 1024**3))
    monkeypatch.setattr(system_info, "_lspci_gpu_name", lambda vendor: "AMD Test GPU")

    assert system_info.detect_gpu(tmp_path) == ("AMD Test GPU", 8.0)


def test_detect_gpu_reads_intel_from_sysfs(monkeypatch, tmp_path):
    device = tmp_path / "card1" / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x8086\n")
    monkeypatch.setattr(system_info, "_lspci_gpu_name", lambda vendor: "Intel Test GPU")

    assert system_info.detect_gpu(tmp_path) == ("Intel Test GPU", 0.0)
