"""PyInstaller entry point for the Refrain application and MCP server."""

if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()

import ctypes
import ctypes.util
import sys

_original_find_library = ctypes.util.find_library


def _find_library(name):
    result = _original_find_library(name)
    if result is not None or name != "mpv":
        return result
    for candidate in ("libmpv.so.2", "libmpv.so.1"):
        try:
            ctypes.CDLL(candidate)
        except OSError:
            continue
        return candidate
    return None


ctypes.util.find_library = _find_library


def _run():
    from refrain.app import main

    return main()


if __name__ == "__main__":
    sys.exit(_run())
