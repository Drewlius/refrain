"""Refrain — a modern local-first music library and player for Linux."""

import sys
import tomllib
from importlib.metadata import version
from pathlib import Path


def _project_version():
    package = Path(__file__).resolve().parent
    if getattr(sys, "frozen", False):
        project = package / "pyproject.toml"
    elif package.parent.name == "src":
        project = package.parent.parent / "pyproject.toml"
    else:
        return version("refrain")
    return tomllib.loads(project.read_text())["project"]["version"]


__version__ = _project_version()
APP_NAME = "Refrain"
