"""First-use AppImage runtime installation tests."""

import subprocess
import sys
from pathlib import Path

import pytest

from refrain import runtime


def test_frozen_reverb_runtime_download_is_atomic_and_reused(monkeypatch, tmp_path):
    target = tmp_path / "runtime"
    calls = []
    statuses = []
    monkeypatch.setattr(runtime, "RUNTIME_DIR", target)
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
    assert statuses[0].startswith("Downloading the Reverb GPU runtime")
    assert statuses[-1] == "Reverb GPU runtime ready"
    assert not list(tmp_path.glob(".reverb-runtime-*"))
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
    assert not target.exists()
    assert not list(tmp_path.glob(".reverb-runtime-*"))
