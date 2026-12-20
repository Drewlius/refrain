"""First-use runtime downloads for optional AppImage speech engines."""

import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REVERB_REQUIREMENTS = (
    "reverb-tts==1.0.1",
    "torch==2.15.0",
    "torchaudio==2.11.1",
    "transformers==5.27.1",
    "kernels==0.19.1",
    "huggingface-hub==2.7.0",
    "numpy==2.5.5",
    "soundfile==0.14.0",
    "safetensors==0.8.0",
)

RUNTIME_DIR = (
    Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    / "refrain"
    / "runtimes"
    / "reverb-1"
)


def report_status(status, message):
    if status is not None:
        status(message)


def prepare_reverb(status=None):
    """Install and expose Reverb's runtime on first use in the AppImage."""
    if "reverb_tts" in sys.modules or importlib.util.find_spec("reverb_tts") is not None:
        return
    if not getattr(sys, "frozen", False):
        return

    import fcntl
    import shutil

    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("The AppImage Reverb runtime installer is unavailable")

    RUNTIME_DIR.parent.mkdir(parents=True, exist_ok=True)
    lock_path = RUNTIME_DIR.parent / "reverb-install.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (RUNTIME_DIR / ".complete").is_file():
            report_status(
                status, "Downloading the Reverb GPU runtime. This is several GB and happens once…"
            )
            temporary = Path(tempfile.mkdtemp(prefix=".reverb-runtime-", dir=RUNTIME_DIR.parent))
            try:
                subprocess.run(
                    [
                        uv,
                        "pip",
                        "install",
                        "--target",
                        str(temporary),
                        "--python",
                        f"{sys.version_info.major}.{sys.version_info.minor}",
                        "--no-compile-bytecode",
                        *REVERB_REQUIREMENTS,
                    ],
                    check=True,
                )
                (temporary / ".complete").write_text("ok\n")
                if RUNTIME_DIR.exists():
                    shutil.rmtree(RUNTIME_DIR)
                temporary.rename(RUNTIME_DIR)
            except Exception:
                shutil.rmtree(temporary, ignore_errors=True)
                raise
        report_status(status, "Reverb GPU runtime ready")

    runtime = str(RUNTIME_DIR)
    if runtime not in sys.path:
        sys.path.insert(0, runtime)
