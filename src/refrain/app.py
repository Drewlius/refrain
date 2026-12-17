"""Application entry point."""

import logging
import sys

from . import APP_NAME, __version__


def _make_icon():
    from pathlib import Path

    from PySide6.QtGui import QIcon

    return QIcon(str(Path(__file__).with_name("refrain.svg")))


def main():
    if "--version" in sys.argv[1:]:
        print(f"{APP_NAME} {__version__}")
        return 0
    if "--mcp" in sys.argv[1:]:
        sys.argv.remove("--mcp")
        from .mcp_server import main as mcp_main

        return mcp_main()
    if "--install-piper" in sys.argv[1:]:
        arguments = [argument for argument in sys.argv[1:] if argument != "--install-piper"]
        voice = arguments[0] if arguments else "en_US-ryan-high"
        from piper_tts.download_voices import download_voice

        from .tts import VOICES_DIR

        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        download_voice(voice, VOICES_DIR)
        print(f"Installed Piper voice {voice} in {VOICES_DIR}")
        return 0

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from .library import Library
    from .mpris import MprisService
    from .player import Player
    from .theme import apply_theme
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setDesktopFileName("refrain")
    app.setWindowIcon(_make_icon())
    app.settings = QSettings(APP_NAME, APP_NAME)
    apply_theme(app, app.settings.value("theme", "System"))

    def _follow_desktop_scheme(*_args):
        if app.settings.value("theme", "System") == "System":
            apply_theme(app, "System")

    app.styleHints().colorSchemeChanged.connect(_follow_desktop_scheme)

    library = Library()
    player = Player()
    mpris = MprisService()
    if not mpris.start():
        logging.getLogger(__name__).warning("MPRIS: could not acquire the D-Bus name")

    window = MainWindow(app, library, player, mpris)
    window.show()
    try:
        return app.exec()
    finally:
        player.close()
        mpris.stop()
        library.close()


if __name__ == "__main__":
    sys.exit(main())
