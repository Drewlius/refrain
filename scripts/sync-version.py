"""Sync release files from pyproject.toml."""

import re
import subprocess
import tomllib
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]


def release_xml(text, version):
    releases = ElementTree.fromstring(text).find("releases")
    if any(entry.get("version") == version for entry in releases):
        return text
    entry = f'    <release version="{version}" date="{date.today()}"/>'
    return text.replace("<releases>", f"<releases>\n{entry}", 1)


def main():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit("Expected a major.minor.patch release")
    subprocess.run(["uv", "lock"], cwd=ROOT, check=True)
    path = ROOT / "data/refrain.metainfo.xml"
    path.write_text(release_xml(path.read_text(), version))


if __name__ == "__main__":
    main()
