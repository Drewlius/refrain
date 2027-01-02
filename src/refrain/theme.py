"""Theme support: follow the desktop session or pick a built-in theme."""

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QProxyStyle, QStyle

ZOOM_MIN = 75
ZOOM_MAX = 175
ZOOM_STEP = 5


def display_zoom(settings):
    return max(ZOOM_MIN, min(ZOOM_MAX, settings.value("display/zoom", 100, type=int)))


def scaled(pixels, zoom):
    return round(pixels * zoom / 100)


class _DisplayStyle(QProxyStyle):
    _metrics = (
        QStyle.PM_ButtonIconSize,
        QStyle.PM_DefaultFrameWidth,
        QStyle.PM_LayoutBottomMargin,
        QStyle.PM_LayoutHorizontalSpacing,
        QStyle.PM_LayoutLeftMargin,
        QStyle.PM_LayoutRightMargin,
        QStyle.PM_LayoutTopMargin,
        QStyle.PM_LayoutVerticalSpacing,
        QStyle.PM_MenuBarHMargin,
        QStyle.PM_MenuBarItemSpacing,
        QStyle.PM_MenuBarVMargin,
        QStyle.PM_SmallIconSize,
        QStyle.PM_TabBarTabHSpace,
        QStyle.PM_TabBarTabVSpace,
    )

    def __init__(self, zoom):
        super().__init__("Fusion")
        self.zoom = zoom

    def pixelMetric(self, metric, option=None, widget=None):
        size = super().pixelMetric(metric, option, widget)
        return max(1, scaled(size, self.zoom)) if metric in self._metrics and size > 0 else size


THEMES = ["System", "Refrain Dark", "Refrain Light", "Catppuccin Mocha", "Nord"]

_DARK = {
    "window": "#1e1f24",
    "base": "#17181c",
    "alt": "#22232a",
    "text": "#e6e6ea",
    "subtext": "#9a9aa5",
    "accent": "#8b7cf6",
    "accent_text": "#ffffff",
    "border": "#33343c",
}
_LIGHT = {
    "window": "#f4f4f6",
    "base": "#ffffff",
    "alt": "#ececf0",
    "text": "#24242a",
    "subtext": "#6a6a75",
    "accent": "#6a5ae0",
    "accent_text": "#ffffff",
    "border": "#d4d4dc",
}
_MOCHA = {
    "window": "#1e1e2e",
    "base": "#181825",
    "alt": "#242438",
    "text": "#cdd6f4",
    "subtext": "#a6adc8",
    "accent": "#cba6f7",
    "accent_text": "#1e1e2e",
    "border": "#45475a",
}
_NORD = {
    "window": "#2e3440",
    "base": "#272c36",
    "alt": "#353c4a",
    "text": "#eceff4",
    "subtext": "#d8dee9",
    "accent": "#88c0d0",
    "accent_text": "#2e3440",
    "border": "#4c566a",
}

_QSS = """
QMainWindow, QDialog {{ background: {window}; }}
QWidget {{ color: {text}; font-size: 13px; }}
QToolBar {{ background: {window}; border: none; spacing: 6px; padding: 6px; }}
QLineEdit, QComboBox, QSpinBox {{
    background: {base}; border: 1px solid {border}; border-radius: 6px;
    padding: 5px 8px; selection-background-color: {accent};
}}
QLineEdit:focus {{ border: 1px solid {accent}; }}
QPushButton {{
    background: {alt}; border: 1px solid {border}; border-radius: 6px; padding: 6px 14px;
}}
QPushButton:hover {{ background: {border}; }}
QPushButton:pressed {{ background: {accent}; color: {accent_text}; }}
QPushButton#accentButton {{ background: {accent}; color: {accent_text}; border: none; }}
QPushButton#accentButton:hover {{ background: {accent}; }}
QFrame#sideBar {{ background: {window}; border-right: 1px solid {border}; }}
QScrollArea#sidebarScroll {{ background: {window}; border: none; }}
QFrame#sideFooter {{ background: {window}; border-top: 1px solid {border}; }}
QLabel#appLogo {{ font-size: 26px; font-weight: 800; color: {accent}; padding: 4px 6px; }}
QPushButton#navButton {{
    text-align: left; padding: 11px 14px; border: none; border-radius: 8px;
    background: {alt}; color: {accent}; font-size: 16px; font-weight: 700;
}}
QPushButton#navButton:hover {{ background: {border}; color: {accent}; }}
QPushButton#navButton:checked {{ background: {accent}; color: {accent_text}; }}
QPushButton#sideIconButton {{
    background: transparent; border: none; border-radius: 8px; padding: 6px;
}}
QPushButton#sideIconButton:hover {{ background: {alt}; }}
QPushButton#sideIconButton:pressed {{ background: {border}; }}
QPushButton#playButton {{ border: none; border-radius: 23px; background: transparent; }}
QPushButton#playButton:hover {{ background: {alt}; }}
QPushButton#transportButton {{ border: none; border-radius: 19px; background: transparent; }}
QPushButton#transportButton:hover {{ background: {alt}; }}
QPushButton#transportToggle {{
    border: 1px solid {border}; border-radius: 8px; background: transparent;
    color: {accent}; font-size: 12px;
}}
QPushButton#transportToggle:hover {{ background: {alt}; color: {accent}; }}
QPushButton#transportToggle:checked {{
    background: {accent}; color: {accent_text}; border-color: {accent}; font-weight: 700;
}}
QPushButton#transportToggle[repeatOnce="true"] {{
    border-color: {accent}; color: {accent};
}}
QLabel#playlistFeedback {{
    background: transparent; color: {accent}; border: 1px solid transparent; border-radius: 6px;
    padding: 8px; font-weight: 700;
}}
QLabel#playlistFeedback[active="true"] {{
    background: {alt}; border-color: {accent};
}}
QLabel#emptyState {{ color: {accent}; font-size: 16px; }}
QListWidget#albumGrid {{ background: {window}; border: none; }}
QListWidget#albumGrid::item {{
    background: {base}; border-radius: 10px; padding: 8px; color: {text};
}}
QListWidget#albumGrid::item:hover {{ background: {alt}; }}
QListWidget#albumGrid::item:selected {{ background: {alt}; color: {accent}; }}
QLabel#nowPlayingCover {{ background: {alt}; border-radius: 8px; }}
QLabel#sideSection {{
    color: {accent}; font-size: 26px; font-weight: 800; padding: 4px 0;
}}
QListWidget#playlistsList {{ background: transparent; border: none; font-size: 15px; }}
QListWidget#playlistsList::item {{
    padding: 8px 10px; border-radius: 6px; background: {alt}; color: {accent};
}}
QListWidget#playlistsList::item:hover {{ background: {border}; }}
QListWidget#playlistsList::item:selected {{ background: {accent}; color: {accent_text}; }}
QPushButton#quickAddButton {{
    border: none; border-radius: 8px; background: transparent; padding: 0;
}}
QPushButton#quickAddButton:hover {{ background: {alt}; }}
QPushButton#quickAddButton:checked {{ background: {accent}; }}
QPushButton#quickAddButton:disabled {{ background: transparent; }}
QPushButton#favoriteButton {{
    border: none; border-radius: 8px; background: transparent; padding: 0;
}}
QPushButton#favoriteButton:hover {{ background: {alt}; }}
QPushButton#favoriteButton:checked {{ background: {accent}; }}
QPushButton#favoriteButton:disabled {{ background: transparent; }}
QTableView, QTreeWidget {{
    background: {base}; alternate-background-color: {alt};
    border: 1px solid {border}; border-radius: 8px; gridline-color: transparent;
    selection-background-color: {accent}; selection-color: {accent_text};
}}
QHeaderView::section {{
    background: {window}; color: {accent}; border: none;
    padding: 6px 8px; font-weight: 600;
}}
QTableView::item {{ padding: 4px 6px; border: none; }}
QSlider::groove:horizontal {{
    height: 5px; background: {border}; border-radius: 2px;
}}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {text}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
}}
QSlider::handle:horizontal:hover {{ background: {accent}; }}
QSlider::groove:vertical {{ width: 5px; background: {border}; border-radius: 2px; }}
QSlider::add-page:vertical {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:vertical {{
    background: {text}; width: 14px; height: 14px; margin: 0 -5px; border-radius: 7px;
}}
QMenu {{ background: {alt}; border: 1px solid {border}; border-radius: 6px; padding: 4px; }}
QMenu::item {{ padding: 6px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {accent}; color: {accent_text}; }}
QStatusBar {{ background: {window}; color: {subtext}; }}
QLabel#nowPlayingTitle {{ font-size: 15px; font-weight: 700; }}
QLabel#nowPlayingTitle, QLabel#nowPlayingArtist, QLabel#trackTotals,
QLabel#elapsedTime, QLabel#trackDuration, QPushButton#advancedSearch {{ color: {accent}; }}
QPushButton#advancedSearch:pressed {{ color: {accent_text}; }}
QLineEdit#librarySearch {{ color: {accent}; placeholder-text-color: {accent}; selection-color: {accent_text}; }}
QLabel#sectionTitle {{ font-size: 18px; font-weight: 700; padding: 4px; }}
QToolTip {{ background: {alt}; color: {text}; border: 1px solid {border}; padding: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {accent}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {border}; border-radius: 4px; min-width: 30px; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border: 1px solid {border}; border-radius: 4px; background: {base};
}}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
"""


def _palette(c):
    p = QPalette()
    p.setColor(QPalette.Window, QColor(c["window"]))
    p.setColor(QPalette.WindowText, QColor(c["text"]))
    p.setColor(QPalette.Base, QColor(c["base"]))
    p.setColor(QPalette.AlternateBase, QColor(c["alt"]))
    p.setColor(QPalette.Text, QColor(c["text"]))
    p.setColor(QPalette.Button, QColor(c["alt"]))
    p.setColor(QPalette.ButtonText, QColor(c["text"]))
    p.setColor(QPalette.ToolTipBase, QColor(c["alt"]))
    p.setColor(QPalette.ToolTipText, QColor(c["text"]))
    p.setColor(QPalette.Highlight, QColor(c["accent"]))
    p.setColor(QPalette.HighlightedText, QColor(c["accent_text"]))
    p.setColor(QPalette.PlaceholderText, QColor(c["subtext"]))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(c["subtext"]))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c["subtext"]))
    return p


def _is_system_dark():
    hints = QGuiApplication.styleHints()
    return hints.colorScheme() == Qt.ColorScheme.Dark


def apply_theme(app, name, zoom=None):
    """Apply a theme by name.  ``System`` follows the desktop light/dark scheme."""
    if zoom is None:
        zoom = display_zoom(app.settings)
    if getattr(app, "_style_zoom", None) != zoom:
        app.setStyle(_DisplayStyle(zoom))
        app._style_zoom = zoom
    if name == "System":
        colors = _DARK if _is_system_dark() else _LIGHT
    else:
        colors = {
            "Refrain Dark": _DARK,
            "Refrain Light": _LIGHT,
            "Catppuccin Mocha": _MOCHA,
            "Nord": _NORD,
        }.get(name, _DARK)
    app.setPalette(_palette(colors))
    stylesheet = _QSS.format(**colors)
    app.setStyleSheet(re.sub(r"(-?\d+)px", lambda m: f"{scaled(int(m[1]), zoom)}px", stylesheet))
