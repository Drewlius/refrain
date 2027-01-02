"""First-use runtime downloads for optional AppImage speech engines."""

import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REVERB_REQUIREMENTS = (
    "reverb-tts==1.0.1",
    "torch==2.11.0",
    "torchaudio==2.11.0",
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
    / "reverb-2"
)


def runtime_dir(backend):
    if backend not in ("auto", "rocm7.2", "cpu"):
        raise ValueError("Invalid Reverb acceleration setting")
    return RUNTIME_DIR / backend


def verify_device(torch, backend):
    if backend == "cpu":
        return "cpu", "CPU (selected)"
    if not torch.cuda.is_available():
        if backend != "auto" or torch.version.hip or torch.version.cuda:
            raise RuntimeError("The installed GPU runtime cannot access a compatible GPU.")
        return "cpu", "CPU (no compatible GPU detected)"
    name = "ROCm" if torch.version.hip else "CUDA"
    if backend.startswith("cu") and name != "CUDA":
        raise RuntimeError("The installed PyTorch build lacks CUDA support.")
    if backend.startswith("rocm") and name != "ROCm":
        raise RuntimeError("The installed PyTorch build lacks ROCm support.")
    # Both HIP and CUDA expose torch.cuda. Force a kernel launch and host read.
    if torch.ones(4, device="cuda").sum().item() != 4:
        raise RuntimeError("GPU calculation failed.")
    return "cuda", f"{name}: {torch.cuda.get_device_name()}"


def _report(status, message):
    if status is not None:
        status(message)


def prepare_reverb(status=None, backend="auto"):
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

    target = runtime_dir(backend)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = RUNTIME_DIR.parent / "reverb-install.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (target / ".complete").is_file():
            _report(
                status, f"Downloading the Reverb runtime ({backend}). This can take several GB…"
            )
            temporary = Path(tempfile.mkdtemp(prefix=".reverb-runtime-", dir=RUNTIME_DIR))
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
                        "--torch-backend",
                        backend,
                        *REVERB_REQUIREMENTS,
                    ],
                    check=True,
                )
                (temporary / ".complete").write_text("ok\n")
                if target.exists():
                    shutil.rmtree(target)
                temporary.rename(target)
            except Exception:
                shutil.rmtree(temporary, ignore_errors=True)
                raise
        _report(status, "Reverb runtime installed")

    runtime = str(target)
    if runtime not in sys.path:
        sys.path.insert(0, runtime)
