"""PyInstaller entry point for the Refrain application and MCP server."""

if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()

import sys

from refrain.app import main


if __name__ == "__main__":
    sys.exit(main())
