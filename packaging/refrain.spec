"""Build Refrain with local playback, MCP, Piper, and Reverb support."""

import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path.cwd()

REVERB_STDLIB = """
__future__ _codecs _collections _compat_pickle _ctypes _imp _interpqueues _interpreters
_io _operator _osx_support _socket _ssl _string _thread _warnings abc annotationlib
argparse array ast asyncio atexit base64 binascii bisect builtins bz2 cProfile cmath code
codecs collections colorsys compression concurrent configparser contextlib contextvars copy
copyreg csv ctypes dataclasses datetime decimal difflib dis doctest email enum errno
faulthandler fcntl filecmp fileinput fnmatch fractions ftplib functools gc getopt getpass
gettext glob graphlib grp gzip hashlib heapq hmac html http importlib inspect io ipaddress
itertools json keyword linecache locale logging lzma marshal math mimetypes mmap multiprocessing
netrc ntpath numbers operator optparse os pathlib pdb pickle pickletools pkgutil platform
posixpath pprint pstats pty pwd py_compile pydoc queue random re readline reprlib resource
rlcompleter runpy secrets select selectors shlex shutil signal socket sqlite3 ssl stat
statistics string struct subprocess sys sysconfig tarfile tempfile termios textwrap threading
time timeit tokenize tomllib trace traceback tracemalloc tty types typing unicodedata unittest
urllib uuid warnings wave weakref webbrowser xml zipfile zipimport zlib zoneinfo
""".split()

for module_name in list(REVERB_STDLIB):
    try:
        specification = importlib.util.find_spec(module_name)
    except (ImportError, ValueError):
        continue
    if specification and specification.submodule_search_locations is not None:
        REVERB_STDLIB.extend(collect_submodules(module_name, on_error="ignore"))

a = Analysis(
    [str(ROOT / "packaging" / "refrain_launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=collect_data_files("piper_tts")
    + [(str(ROOT / "src" / "refrain" / "refrain.svg"), "refrain"),
       (str(ROOT / "pyproject.toml"), "refrain")],
    hiddenimports=REVERB_STDLIB
    + [
        "cmath",
        "gi.repository.Gio",
        "gi.repository.GLib",
        "graphlib",
        "mcp.server.mcpserver",
        "mcp.server.stdio",
        "onnxruntime",
        "piper",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "cuda",
        "huggingface_hub",
        "kernels",
        "nvidia",
        "reverb_tts",
        "safetensors",
        "torch",
        "torchaudio",
        "transformers",
        "triton",
        "verbalis",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="refrain",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="refrain",
)
