"""Application entry point."""

import logging
import sys

from . import APP_NAME


def _make_icon():
    """Draw a simple note icon so no binary assets are needed."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#8b7cf6"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(0, 0, 64, 64, 14, 14)
    painter.setPen(QColor("#ffffff"))
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(14, 40, 16, 12)
    painter.drawRect(26, 14, 4, 32)
    painter.drawRect(26, 14, 22, 6)
    painter.end()
    return QIcon(pixmap)


def main():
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
