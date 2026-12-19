"""Application and tray icon tests."""

import os
import sys
import tomllib
from pathlib import Path
from types import ModuleType

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from refrain import __version__, mcp_server, tts
from refrain.app import _make_icon, main

_app = QApplication.instance() or QApplication([])


def test_packaged_icon_loads_for_application_and_tray():
    icon = _make_icon()
    assert not icon.isNull()
    assert not icon.pixmap(64, 64).isNull()
    assert Path("src/refrain/refrain.svg").is_file()
    assert "Icon=refrain" in Path("data/refrain.desktop").read_text().splitlines()


def test_release_version_is_consistent():
    project = tomllib.loads(Path("pyproject.toml").read_text())
    assert __version__ == project["project"]["version"] == "1.1.0"


def test_version_option(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["refrain", "--version"])
    assert main() == 0
    assert capsys.readouterr().out == f"Refrain {__version__}\n"


def test_mcp_option_uses_stdio_server(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "main", lambda: calls.append(True) or 0)
    monkeypatch.setattr(sys, "argv", ["refrain", "--mcp"])

    assert main() == 0
    assert calls == [True]
    assert sys.argv == ["refrain"]


def test_install_piper_downloads_into_library_voice_directory(monkeypatch, tmp_path):
    calls = []
    package = ModuleType("piper_tts")
    package.__path__ = []
    downloads = ModuleType("piper_tts.download_voices")
    downloads.download_voice = lambda voice, directory: calls.append((voice, directory))
    monkeypatch.setitem(sys.modules, "piper_tts", package)
    monkeypatch.setitem(sys.modules, "piper_tts.download_voices", downloads)
    monkeypatch.setattr(tts, "VOICES_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["refrain", "--install-piper", "en_US-ryan-high"])

    assert main() == 0
    assert calls == [("en_US-ryan-high", tmp_path)]
