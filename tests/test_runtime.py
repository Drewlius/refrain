"""First-use AppImage runtime installation tests."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from refrain import runtime


def test_frozen_reverb_runtime_download_is_atomic_and_reused(monkeypatch, tmp_path):
    target = tmp_path / "runtime" / "auto"
    calls = []
    statuses = []
    monkeypatch.setattr(runtime, "RUNTIME_DIR", target.parent)
    monkeypatch.setattr(runtime.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: "/fake/uv")

    def install(command, check):
        assert check is True
        calls.append(command)
        destination = Path(command[command.index("--target") + 1])
        (destination / "reverb_tts").mkdir()

    monkeypatch.setattr(runtime.subprocess, "run", install)

    runtime.prepare_reverb(status=statuses.append)
    runtime.prepare_reverb(status=statuses.append)

    assert len(calls) == 1
    assert (target / ".complete").is_file()
    assert str(target) in sys.path
    assert calls[0][calls[0].index("--torch-backend") + 1] == "auto"
    assert statuses[-1] == "Reverb runtime installed"
    assert not list(tmp_path.rglob(".reverb-runtime-*"))
    sys.path.remove(str(target))


def test_failed_runtime_download_cleans_temporary_directory(monkeypatch, tmp_path):
    target = tmp_path / "runtime"
    monkeypatch.setattr(runtime, "RUNTIME_DIR", target)
    monkeypatch.setattr(runtime.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: "/fake/uv")

    def fail(command, check):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(runtime.subprocess, "run", fail)

    with pytest.raises(subprocess.CalledProcessError):
        runtime.prepare_reverb()
    assert not (target / "auto").exists()
    assert not list(tmp_path.rglob(".reverb-runtime-*"))


@pytest.mark.parametrize("hip, name", [(True, "ROCm"), (False, "CUDA")])
def test_verify_gpu(hip, name):
    torch = SimpleNamespace(
        version=SimpleNamespace(hip=hip, cuda=not hip),
        cuda=SimpleNamespace(is_available=lambda: True, get_device_name=lambda: "GPU"),
        ones=lambda n, device: SimpleNamespace(sum=lambda: SimpleNamespace(item=lambda: n)),
    )
    assert runtime.verify_device(torch, "auto") == ("cuda", f"{name}: GPU")
    assert runtime.verify_device(torch, "cpu")[0] == "cpu"
    torch.cuda.is_available = lambda: False
    with pytest.raises(RuntimeError, match="compatible GPU"):
        runtime.verify_device(torch, "auto")
    torch.version = SimpleNamespace(hip=None, cuda=None)
    assert runtime.verify_device(torch, "auto")[0] == "cpu"
    with pytest.raises(RuntimeError):
        runtime.verify_device(torch, "rocm7.2")
