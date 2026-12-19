"""Hardware information used to judge whether Reverb will run well here."""

import logging
import re
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

_GPU_VENDORS = {
    "0x10de": "NVIDIA",
    "0x1002": "AMD",
    "0x8086": "Intel",
}


def _read_text(path):
    try:
        return path.read_text().strip()
    except Exception:
        return ""


def _nvidia_gpu():
    """Name and VRAM from nvidia-smi, used only for NVIDIA hardware."""
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        ).stdout.strip()
        name, memory = output.splitlines()[0].split(",")
        return name.strip(), round(int(memory.strip()) / 1024, 1)
    except Exception:
        log.debug("nvidia-smi unavailable", exc_info=True)
        return None


def _lspci_gpu_name(vendor):
    """Marketing name for a GPU vendor from lspci, when available."""
    try:
        output = subprocess.run(
            ["lspci"],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        ).stdout
    except Exception:
        log.debug("lspci unavailable", exc_info=True)
        return None
    for line in output.splitlines():
        if not any(
            kind in line
            for kind in ("VGA compatible controller", "3D controller", "Display controller")
        ):
            continue
        if vendor == "AMD" and not any(word in line for word in ("AMD", "ATI")):
            continue
        if vendor != "AMD" and vendor not in line:
            continue
        return line.split(":", 2)[-1].strip()
    return None


def detect_gpu(drm_root=None):
    """Detect any vendor's GPU from the Linux DRM subsystem.

    Vendor and dedicated VRAM come from sysfs where the driver exposes
    them. Vendor-specific tools are only a fallback for details sysfs
    does not provide, never the sole detection path.
    """
    if drm_root is None:
        drm_root = Path("/sys/class/drm")
    for card in sorted(drm_root.iterdir() if drm_root.exists() else []):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        vendor = _GPU_VENDORS.get(_read_text(device / "vendor").lower())
        if vendor is None:
            continue
        vram_gb = 0.0
        for filename in ("mem_info_vram_total", "mem_info_vis_vram_total"):
            raw = _read_text(device / filename)
            if raw.isdigit():
                vram_gb = round(int(raw) / 1024**3, 1)
                break
        name = vendor
        if vendor == "NVIDIA" and not vram_gb:
            details = _nvidia_gpu()
            if details is not None:
                name, vram_gb = details
        if name == vendor:
            name = _lspci_gpu_name(vendor) or vendor
        return name, vram_gb
    return None, 0.0


def recommended_quality(vram_gb):
    if vram_gb >= 12:
        return "fp32"
    if vram_gb >= 8:
        return "fp16"
    return "int8"


def system_report():
    """Hardware facts that decide whether Reverb will run well here."""
    gpu, vram_gb = detect_gpu()
    ram_gb = 0.0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                ram_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
                break
    except Exception:
        log.debug("could not read /proc/meminfo", exc_info=True)
    return {
        "gpu": gpu,
        "vram_gb": vram_gb,
        "ram_gb": ram_gb,
        "disk_free_gb": round(shutil.disk_usage(Path.home()).free / 1024**3, 1),
        "recommended_quality": recommended_quality(vram_gb),
    }
