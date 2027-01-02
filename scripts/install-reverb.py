"""Select Reverb's PyTorch wheels before installing the source checkout."""

import subprocess
import sys


def installed_backend():
    # Inspect the libraries in a child so the installer never holds them open.
    # PyPI package metadata can omit the CUDA suffix reported by the module.
    probe = """
import torch, torchaudio
for module in (torch, torchaudio):
    print(module.__version__.partition('+')[2])
"""
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=False
    )
    if result.returncode == 0:
        return result.stdout.splitlines()
    return []


def select_wheels(uv, backend):
    result = subprocess.run(
        [
            uv,
            "pip",
            "compile",
            "--python",
            sys.executable,
            "--torch-backend",
            backend,
            "--no-deps",
            "--no-header",
            "--no-annotate",
            "-",
        ],
        input="torch\ntorchaudio\n",
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    wheels = result.stdout.splitlines()
    builds = [wheel.partition("+")[2] for wheel in wheels]
    if len(builds) != 2 or not builds[0] or builds[0] != builds[1]:
        raise SystemExit(f"Could not resolve matching PyTorch builds: {wheels}")
    print(f"Selected PyTorch backend: {builds[0]}", flush=True)
    return [] if installed_backend() == builds else wheels


def main(uv, backend, extras):
    wheels = select_wheels(uv, backend)
    subprocess.run(
        [
            uv,
            "pip",
            "install",
            "--python",
            sys.executable,
            "--torch-backend",
            backend,
            "-e",
            f".[{extras}]",
            *wheels,
        ],
        check=True,
    )
    from refrain.runtime import verify_device

    try:
        import torch
        from reverb_tts import TTS  # noqa: F401

        _, description = verify_device(torch, backend)
    except Exception as exc:
        raise SystemExit(
            f"Reverb verification failed: {exc}\n"
            "To use CPU, retry with UV_TORCH_BACKEND=cpu ./install.sh --with-reverb"
        ) from exc
    print(f"Reverb device: {description}")


if __name__ == "__main__":
    main(*sys.argv[1:])
