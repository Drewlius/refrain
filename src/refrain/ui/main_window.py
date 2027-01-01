"""Refrain main window: library view, playback bar, tray, MPRIS bridge."""

import logging
import math
import multiprocessing
import random
import re
import sqlite3
import threading
import time
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import (
    QAbstractTableModel,
    QDir,
    QEasingCurve,
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRunnable,
    QSize,
    QSocketNotifier,
    Qt,
    QThread,
    QThreadPool,
    QTimeLine,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFileSystemModel,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QTreeView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .. import APP_NAME, __version__
from ..control import ControlServer
from ..dj import dj_preferences
from ..library import Track
from ..scrobbler import Scrobbler, qualifies_for_scrobble
from ..search import tag_query, track_filter
from ..tags import SUPPORTED_EXTENSIONS, read_tags, write_tags
from ..theme import ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, apply_theme, display_zoom, scaled
from ..tts import play_wav, release_reverb, synthesize_announcement
from .covers import cover_image, cover_pixmap, cover_source
from .eq_dialog import EqualizerDialog
from .settings_dialog import SettingsDialog, ZoomControl
from .tag_editor import TagEditorDialog
from .track_table import LibraryHeader, TrackTableView

log = logging.getLogger(__name__)

COLUMNS = ["Title", "Artist", "Album", "Track", "Date", "Genre", "Length", "Plays"]
COLUMN_WIDTHS = (230, 175, 185, 70, 105, 100, 75, 60)
SORT_FIELDS = ("title", "artist", "album", "track", "year", "genre", "duration")


def natural_key(value):
    if isinstance(value, (int, float)):
        return value
    return tuple(
        int(part) if i % 2 else part
        for i, part in enumerate(re.split(r"([0-9]+)", value.casefold()))
    )


def context_rows(view, pos):
    index = view.indexAt(pos)
    if not index.isValid():
        return []
    selection = view.selectionModel()
    if selection.isSelected(index):
        return sorted(selection.selectedRows(), key=lambda row: row.row())
    return [index.siblingAtColumn(0)]


GROUP_TRACK_IDS = Qt.UserRole + 1


class LibraryGroupItem(QTreeWidgetItem):
    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        return natural_key(self.data(column, Qt.DisplayRole)) < natural_key(
            other.data(column, Qt.DisplayRole)
        )


def format_duration(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def themed_side_icon(kind, color, size=24):
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(1.8)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    if kind == "folder":
        painter.drawRoundedRect(3, 8, 18, 11, 2, 2)
        painter.drawPolyline([QPoint(3, 8), QPoint(3, 6), QPoint(9, 6), QPoint(11, 8)])
    elif kind == "rescan":
        painter.drawArc(4, 4, 16, 16, 35 * 16, 285 * 16)
        painter.drawPolyline([QPoint(17, 3), QPoint(20, 7), QPoint(15, 8)])
    elif kind == "equalizer":
        painter.setBrush(QColor(color))
        painter.setPen(Qt.NoPen)
        for x, top in ((5, 12), (10, 6), (15, 15), (20, 9)):
            painter.drawRoundedRect(x - 1, top, 3, 20 - top, 1, 1)
    elif kind == "settings":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        gear = QPainterPath()
        for tooth in range(8):
            base = tooth * 45
            for offset, radius in ((-20, 7.0), (-11, 9.6), (11, 9.6), (20, 7.0)):
                angle = math.radians(base + offset - 90)
                point = QPointF(12 + radius * math.cos(angle), 12 + radius * math.sin(angle))
                if tooth == 0 and offset == -20:
                    gear.moveTo(point)
                else:
                    gear.lineTo(point)
        gear.closeSubpath()
        gear.addEllipse(QPointF(12, 12), 3.0, 3.0)
        gear.setFillRule(Qt.OddEvenFill)
        painter.drawPath(gear)
    painter.end()
    return QIcon(pixmap)


def _transport_pixmap(kind, color, filled, size=28):
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(2.2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QColor(color) if filled else Qt.NoBrush)
    center = size / 2
    if kind == "plus":
        arm = size * 0.30
        painter.drawLine(int(center - arm), int(center), int(center + arm), int(center))
        painter.drawLine(int(center), int(center - arm), int(center), int(center + arm))
    elif kind == "heart":
        unit = size / 24
        path = QPainterPath()
        path.moveTo(12 * unit, 20 * unit)
        path.cubicTo(5 * unit, 14 * unit, 4 * unit, 11 * unit, 4 * unit, 9 * unit)
        path.cubicTo(4 * unit, 6 * unit, 6 * unit, 4.5 * unit, 8 * unit, 4.5 * unit)
        path.cubicTo(10 * unit, 4.5 * unit, 11.5 * unit, 5.5 * unit, 12 * unit, 7 * unit)
        path.cubicTo(12.5 * unit, 5.5 * unit, 14 * unit, 4.5 * unit, 16 * unit, 4.5 * unit)
        path.cubicTo(18 * unit, 4.5 * unit, 20 * unit, 6 * unit, 20 * unit, 9 * unit)
        path.cubicTo(20 * unit, 11 * unit, 19 * unit, 14 * unit, 12 * unit, 20 * unit)
        painter.drawPath(path)
    painter.end()
    return pixmap


def transport_icon(kind, color, active_color, size=28):
    icon = QIcon()
    unchecked = _transport_pixmap(kind, color, False, size)
    checked = _transport_pixmap(kind, active_color, True, size)
    for mode in (QIcon.Normal, QIcon.Active):
        icon.addPixmap(unchecked, mode, QIcon.Off)
        icon.addPixmap(checked, mode, QIcon.On)
    return icon


class TracksModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._tracks = []
        self._play_counts = {}

    def set_tracks(self, tracks, play_counts=None, sort=None):
        self.beginResetModel()
        self._tracks = tracks
        self._play_counts = play_counts or {}
        if sort is not None:
            self._tracks = sorted(self._tracks, **self._sort_options(*sort))
        self.endResetModel()

    def _sort_options(self, column, order):
        def key(track):
            if column == len(SORT_FIELDS):
                return self._play_counts.get(track.id, (0, 0))[0]
            return natural_key(getattr(track, SORT_FIELDS[column]))

        return {"key": key, "reverse": order == Qt.DescendingOrder}

    def sort(self, column, order=Qt.AscendingOrder):
        self.layoutAboutToBeChanged.emit()
        persistent = self.persistentIndexList()
        options = self._sort_options(column, order)
        key = options["key"]
        rows = sorted(
            range(len(self._tracks)),
            key=lambda row: key(self._tracks[row]),
            reverse=options["reverse"],
        )
        positions = {old: new for new, old in enumerate(rows)}
        self._tracks = [self._tracks[row] for row in rows]
        self.changePersistentIndexList(
            persistent, [self.index(positions[index.row()], index.column()) for index in persistent]
        )
        self.layoutChanged.emit()

    def track_at(self, row):
        if 0 <= row < len(self._tracks):
            return self._tracks[row]
        return None

    @property
    def tracks(self):
        return self._tracks

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._tracks)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        track = self._tracks[index.row()]
        if role == Qt.DisplayRole:
            count, last = self._play_counts.get(track.id, (0, 0))
            values = [
                track.title,
                track.artist,
                track.album,
                track.track,
                track.year,
                track.genre,
                format_duration(track.duration),
                str(count) if count else "",
            ]
            return values[index.column()]
        if role == Qt.ToolTipRole:
            count, last = self._play_counts.get(track.id, (0, 0))
            if count:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last))
                return f"Played {count} times, last on {when}"
        if role == Qt.TextAlignmentRole and index.column() in (3, 4, 6, 7):
            return Qt.AlignRight | Qt.AlignVCenter
        if role == Qt.UserRole:
            return track.id
        return None


class _LibrarySourceDialog(QDialog):
    """Picker that returns one directory or one audio file.

    QFileDialog has no file-or-directory mode, so this uses a file-system
    tree directly: a single click only selects, a double click enters a
    directory or opens a file, and Add returns the selected directory or
    audio file. Directories are always shown; only directories and
    supported audio files can be added.
    """

    def __init__(self, parent, start_dir):
        super().__init__(parent)
        self.setWindowTitle("Add to Library")
        zoom = getattr(parent, "_zoom", 100)
        self.resize(scaled(560, zoom), scaled(420, zoom))
        self._selected_path = None
        self._current_dir = str(start_dir)
        self._model = QFileSystemModel(self)
        self._model.setFilter(QDir.Dirs | QDir.Files | QDir.NoDotAndDotDot)

        layout = QVBoxLayout(self)
        self._path_label = QLabel(self._current_dir)
        self._path_label.setWordWrap(True)
        layout.addWidget(self._path_label)
        self._view = QTreeView(self)
        self._view.setModel(self._model)
        self._view.setSelectionMode(QAbstractItemView.SingleSelection)
        self._view.setSelectionBehavior(QAbstractItemView.SelectRows)
        for column in range(1, self._model.columnCount()):
            self._view.setColumnHidden(column, True)
        self._view.activated.connect(self._activated)
        self._view.selectionModel().selectionChanged.connect(self._update_buttons)
        layout.addWidget(self._view, 1)

        buttons = QHBoxLayout()
        self._up_button = QPushButton("Up")
        self._up_button.clicked.connect(self._go_up)
        buttons.addWidget(self._up_button)
        home_button = QPushButton("Home")
        home_button.clicked.connect(lambda: self._navigate_to(str(Path.home())))
        buttons.addWidget(home_button)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self._add_button = QPushButton("Add")
        self._add_button.clicked.connect(self._accept_selection)
        buttons.addWidget(self._add_button)
        layout.addLayout(buttons)
        self._navigate_to(self._current_dir)
        self._update_buttons()

    def selected_path(self):
        return self._selected_path

    def current_directory(self):
        return self._current_dir

    def _navigate_to(self, path):
        if not Path(path).is_dir():
            return
        self._current_dir = str(path)
        root = self._model.setRootPath(self._current_dir)
        self._view.setRootIndex(root)
        self._model.fetchMore(root)
        self._path_label.setText(self._current_dir)
        self._up_button.setEnabled(Path(self._current_dir).parent != Path(self._current_dir))
        self._update_buttons()

    def _go_up(self):
        self._navigate_to(str(Path(self._current_dir).parent))

    def _selection_path(self):
        index = self._view.currentIndex()
        return Path(self._model.filePath(index)) if index.isValid() else None

    def _activated(self, index):
        path = Path(self._model.filePath(index))
        if path.is_dir():
            self._navigate_to(str(path))
        elif path.suffix.lower() in SUPPORTED_EXTENSIONS:
            self._accept_selection()

    def _accept_selection(self):
        path = self._selection_path()
        if path is not None and (path.is_dir() or path.suffix.lower() in SUPPORTED_EXTENSIONS):
            self._selected_path = str(path)
            self.accept()

    def _update_buttons(self, *args):
        path = self._selection_path()
        self._add_button.setEnabled(
            path is not None and (path.is_dir() or path.suffix.lower() in SUPPORTED_EXTENSIONS)
        )


class ScanWorker(QThread):
    progressed = Signal(int, int, str)
    finished_scan = Signal(int, int)

    def __init__(self, library, roots, parent=None):
        super().__init__(parent)
        self._library = library
        self._roots = roots

    def run(self):
        try:
            added, updated = self._library.scan(
                self._roots,
                progress=lambda done, total, path: self.progressed.emit(
                    done, total, str(path) if path else ""
                ),
            )
            self.finished_scan.emit(added, updated)
        except Exception:
            log.exception("Library scan failed")
            self.finished_scan.emit(0, 0)


class AlbumCoverWorker(QRunnable):
    def __init__(self, bridge, generation, path, text, size):
        super().__init__()
        self.bridge = bridge
        self.generation = generation
        self.path = path
        self.text = text
        self.size = size

    def run(self):
        image = cover_image(self.path, self.text, self.size)
        self.bridge.album_cover_ready.emit(self.generation, self.path, image)


class _Bridge(QObject):
    """Marshals mpv-thread and D-Bus-thread callbacks onto the Qt thread."""

    player_event = Signal(str, object)
    mpris_action = Signal(str, object)
    announcement_ready = Signal(object)
    album_cover_ready = Signal(int, str, object)
    reveal_failed = Signal(str)


class MainWindow(QMainWindow):
    def __init__(self, app, library, player, mpris):
        super().__init__()
        self.app = app
        self.library = library
        self.player = player
        self.mpris = mpris
        self.settings = app.settings
        self._queue = []
        self._current = None
        self._playback_history = []
        self._playback_future = []
        self._restart_deadline = 0
        self._shuffle = False
        self._repeat = "None"  # None | All | One
        self._seeking = False
        self._scan_worker = None
        self._cover_pool = QThreadPool(self)
        self._cover_pool.setMaxThreadCount(2)
        self._album_cover_generation = 0
        self._album_cover_items = {}
        self._album_cover_pending = {}
        self._albums_signature = None
        self._cover_animation = None
        self._floating_cover = None
        self._really_quit = False
        self._view_playlist = None  # playlist id when viewing a playlist
        self._view_key = "tracks"
        self._group_track_ids = None
        self._view_history = []
        self._view_future = []
        self._navigating_history = False
        self._track_sorts = {}
        self._play_started = None  # (track, monotonic) for play-history tracking
        self._pending_announcements = {}
        self._ready_announcements = {}
        self._synthesis_backlog = []
        self._synthesis_active = False
        self._synthesis_process = None
        self._synthesis_jobs = None
        self._synthesis_results = None
        self._synthesis_notifier = None
        self._synthesis_generation = 0
        self._track_synthesis_generations = {}
        self._deferred_track = None
        self._announcement_backlog = []
        self._announcement_active = False
        self._announcement_speaking = False
        self._announcement_items = []
        self._duck_amount = 0.0
        self._dj_preferences = dj_preferences(self.settings)
        self._announcement_ramp_duration = 0.75
        self._announcement_timeline = None
        self._prepared_transition = None
        self._preparing_track_id = None
        self._transition = None
        self.scrobbler = Scrobbler(
            token=self.settings.value("listenbrainz/token", ""),
            enabled=self.settings.value("listenbrainz/enabled", True, type=bool),
        )

        self.setWindowTitle(APP_NAME)
        self.resize(1100, 700)
        self._zoom = 100
        self._build_ui()
        self.app.installEventFilter(self)
        self._build_menu()
        self._build_tray()
        self._wire_events()
        self._restore_settings()
        self._apply_background_settings()
        self.refresh_library()
        self.refresh_playlists()
        self._control = ControlServer(self)
        self._control.handler = self._on_control_command

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ------------------------------------------------------------- sidebar
        sidebar = QFrame()
        sidebar.setObjectName("sideBar")
        self.side_layout = side = QVBoxLayout(sidebar)
        side.setContentsMargins(14, 18, 14, 4)
        side.setSpacing(4)

        logo = QLabel("♪  Refrain")
        logo.setObjectName("appLogo")
        logo.setAlignment(Qt.AlignCenter)
        side.addWidget(logo)
        side.addSpacing(18)
        self.logo_spacing = side.itemAt(side.count() - 1)

        self._nav_buttons = {}
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(False)
        for key, label in [
            ("tracks", "Tracks"),
            ("albums", "Albums"),
            ("artists", "Artists"),
            ("favorites", "Favorites"),
            ("recent", "Recent Plays"),
            ("top", "Top Plays"),
            ("least", "Least Played"),
        ]:
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked, k=key: self.show_view(k))
            self._nav_group.addButton(button)
            self._nav_buttons[key] = button
            side.addWidget(button)
        self._nav_buttons["tracks"].setChecked(True)

        side.addSpacing(16)
        self.playlist_spacing = side.itemAt(side.count() - 1)
        playlists_header_frame = QFrame()
        playlists_header_frame.setFrameShape(QFrame.NoFrame)
        playlists_header = QHBoxLayout(playlists_header_frame)
        playlists_header.setContentsMargins(0, 0, 0, 0)
        playlists_header.setSpacing(0)
        playlists_label = QLabel("Playlists")
        playlists_label.setObjectName("sideSection")
        playlists_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        playlists_label.setIndent(0)
        playlists_label.setMinimumWidth(0)
        playlists_header.addStretch(1)
        playlists_header.addWidget(playlists_label)
        self.new_playlist_button = new_playlist = QPushButton()
        new_playlist.setObjectName("sideIconButton")
        new_playlist.setFixedSize(28, 28)
        new_playlist.setToolTip("New playlist")
        new_playlist.setCursor(Qt.PointingHandCursor)
        new_playlist.clicked.connect(lambda: self.new_playlist())
        # Offset the button down 5px and left 3px: the top margin drops it,
        # and the 6px right margin shifts the centered wrapper left 3px
        # while keeping the button at the wrapper's left edge.
        self.new_playlist_wrapper = QWidget()
        new_playlist_layout = QVBoxLayout(self.new_playlist_wrapper)
        new_playlist_layout.setContentsMargins(0, 5, 6, 0)
        new_playlist_layout.addWidget(new_playlist)
        playlists_header.addWidget(self.new_playlist_wrapper)
        playlists_header.addStretch(1)
        side.addWidget(playlists_header_frame)

        self.playlists_list = QListWidget()
        self.playlists_list.setObjectName("playlistsList")
        self.playlists_list.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.playlists_list.setTextElideMode(Qt.ElideNone)
        self.playlists_list.itemActivated.connect(
            lambda item: self.show_playlist(item.data(Qt.UserRole))
        )
        self.playlists_list.itemClicked.connect(
            lambda item: self.show_playlist(item.data(Qt.UserRole))
        )
        self.playlists_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.playlists_list.customContextMenuRequested.connect(self._playlist_menu)
        side.addWidget(self.playlists_list, 1)

        self.side_footer = footer = QFrame()
        footer.setObjectName("sideFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(6, 4, 6, 2)
        footer_layout.setSpacing(8)
        footer_layout.addStretch(1)
        self.side_action_buttons = {}
        for kind, tooltip, slot in [
            ("settings", "settings", self.show_settings),
            ("equalizer", "Equalizer", self.show_equalizer),
            ("folder", "Add to Library", self.add_to_library),
            ("rescan", "Sync Library", self.rescan),
        ]:
            button = QPushButton()
            button.setObjectName("sideIconButton")
            button.setToolTip(tooltip)
            button.setFixedSize(38, 38)
            button.setIconSize(QSize(22, 22))
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(slot)
            self.side_action_buttons[kind] = button
            footer_layout.addWidget(button)
        footer_layout.addStretch(1)
        side.addWidget(footer)
        self._refresh_side_icons()
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("sidebarScroll")
        self.sidebar_scroll.setFrameShape(QFrame.NoFrame)
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setWidget(sidebar)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self.sidebar_scroll)

        # ------------------------------------------------------------- content
        self.content_layout = content = QVBoxLayout()
        content.setContentsMargins(16, 12, 16, 0)
        content.setSpacing(10)

        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search your music…")
        self.search.setToolTip('Try artist:"An Artist" album:"An Album" year:2020 genre:rock')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_library)
        search_row.addWidget(self.search, 1)
        advanced = QPushButton("Advanced Search…")
        advanced.clicked.connect(self._advanced_search)
        search_row.addWidget(advanced)
        content.addLayout(search_row)

        self.playlist_feedback = QLabel()
        self.playlist_feedback.setObjectName("playlistFeedback")
        self.playlist_feedback.setAlignment(Qt.AlignCenter)
        self.playlist_feedback.setWordWrap(True)
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self._clear_playlist_feedback)

        self.import_button = QPushButton("Select a music folder to scan…")
        self.import_button.setObjectName("accentButton")
        self.import_button.clicked.connect(self.add_folder)
        content.addWidget(self.import_button)

        self.model = TracksModel(self)
        self.table = TrackTableView()
        header = LibraryHeader(COLUMN_WIDTHS, (0, 1, 2), self.table)
        self.table.setHorizontalHeader(header)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._sort_tracks)
        for column in (3, 4, 5):
            self.table.setColumnHidden(column, True)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        self.table.doubleClicked.connect(self._row_activated)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)

        self.empty_label = QLabel("No tracks to show.", self.table.viewport())
        self.empty_label.setObjectName("emptyState")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setVisible(False)
        self.empty_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.table.viewport().installEventFilter(self)

        self.albums_grid = QListWidget()
        self.albums_grid.setObjectName("albumGrid")
        self.albums_grid.setViewMode(QListWidget.IconMode)
        self.albums_grid.setIconSize(QSize(150, 150))
        self.albums_grid.setGridSize(QSize(186, 216))
        self.albums_grid.setResizeMode(QListWidget.Fixed)
        self._album_fit_timer = QTimer(self)
        self._album_fit_timer.setSingleShot(True)
        self._album_fit_timer.setInterval(100)
        self._album_fit_timer.timeout.connect(self._fit_album_wall)
        self.albums_grid.setMovement(QListWidget.Static)
        self.albums_grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.albums_grid.setWordWrap(True)
        self.albums_grid.setSpacing(0)
        self.albums_grid.viewport().installEventFilter(self)
        self.albums_grid.itemActivated.connect(self._album_activated)

        self.artists_list = self._build_artists_list()
        self.artists_list.itemActivated.connect(self._artist_activated)
        for view in (self.albums_grid, self.artists_list):
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(
                lambda pos, view=view: self._group_menu(view, pos)
            )

        self.views = QStackedWidget()
        self.views.addWidget(self.table)
        self.views.addWidget(self.albums_grid)
        self.views.addWidget(self.artists_list)
        content.addWidget(self.views, 1)

        self.player_layout = self._build_player_bar()
        content.addLayout(self.player_layout)
        root.addLayout(content, 1)
        self.setCentralWidget(central)
        self.statusBar().hide()

    def _build_artists_list(self):
        view = QTreeWidget()
        view.setRootIsDecorated(False)
        view.setAlternatingRowColors(True)
        view.setSelectionBehavior(QAbstractItemView.SelectRows)
        view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        view.setHeader(LibraryHeader((265, 85), (0,), view))
        view.setHeaderLabels(("Artist", "Tracks"))
        view.setSortingEnabled(True)
        view.sortItems(0, Qt.AscendingOrder)
        return view

    def _build_menu(self):
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("&File")
        file_menu.addAction("Add Folder…", self.add_folder)
        file_menu.addAction("Add Files…", self.add_files)
        file_menu.addAction("Rescan Library", self.rescan)
        file_menu.addAction("New Playlist…", self.new_playlist)
        file_menu.addSeparator()
        file_menu.addAction("Quit", self.quit_app, "Ctrl+Q")

        edit_menu = menu_bar.addMenu("&Edit")
        edit_menu.addAction("Settings…", self.show_settings, "Ctrl+,")
        edit_menu.addAction("Equalizer…", self.show_equalizer)

        view_menu = menu_bar.addMenu("&View")
        for key, button in self._nav_buttons.items():
            view_menu.addAction(button.text(), lambda checked=False, key=key: self.show_view(key))
        view_menu.addSeparator()
        self.menu_zoom = None
        if not menu_bar.isNativeMenuBar():
            zoom_action = QWidgetAction(view_menu)
            self.menu_zoom = ZoomControl(display_zoom(self.settings))
            self.menu_zoom.changed.connect(self._save_zoom)
            zoom_action.setDefaultWidget(self.menu_zoom)
            view_menu.addAction(zoom_action)
        view_menu.addAction("Display Zoom…", lambda: self.show_settings(display=True))
        view_menu.addAction("Zoom In", lambda: self._save_zoom(self._zoom + ZOOM_STEP), "Ctrl++")
        view_menu.addAction("Zoom Out", lambda: self._save_zoom(self._zoom - ZOOM_STEP), "Ctrl+-")
        view_menu.addAction("Reset Zoom", lambda: self._save_zoom(100), "Ctrl+0")

        help_menu = menu_bar.addMenu("&Help")
        help_menu.addAction(
            "Refrain on GitHub",
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/Drewlius/refrain")),
        )
        help_menu.addAction(
            "About Refrain",
            lambda: QMessageBox.about(self, APP_NAME, f"{APP_NAME} {__version__}"),
        )

    def _save_zoom(self, value):
        value = max(ZOOM_MIN, min(ZOOM_MAX, value))
        self.settings.setValue("display/zoom", value)
        self._apply_zoom(value)

    def _refresh_side_icons(self, size=22):
        buttons = getattr(self, "side_action_buttons", None)
        if not buttons:
            return
        color = self.app.palette().color(QPalette.Highlight)
        for kind, button in buttons.items():
            button.setIcon(themed_side_icon(kind, color, max(24, size)))
            button.setIconSize(QSize(size, size))
        plus = getattr(self, "new_playlist_button", None)
        if plus is not None:
            active = self.app.palette().color(QPalette.HighlightedText)
            plus.setIcon(transport_icon("plus", color, active, max(24, size)))
            plus.setIconSize(QSize(size, size))

    def _refresh_transport_icons(self, size=26):
        palette = self.app.palette()
        color = palette.color(QPalette.Highlight)
        active = palette.color(QPalette.HighlightedText)
        for kind, button in (
            ("plus", getattr(self, "quick_add_button", None)),
            ("heart", getattr(self, "favorite_button", None)),
        ):
            if button is not None:
                button.setIcon(transport_icon(kind, color, active, max(28, size)))
                button.setIconSize(QSize(size, size))

    def _apply_zoom(self, value):
        previous = self._zoom
        self._zoom = value
        apply_theme(self.app, self.settings.value("theme", "System"), value)
        if self.menu_zoom is not None:
            self.menu_zoom.blockSignals(True)
            self.menu_zoom.set_value(value)
            self.menu_zoom.blockSignals(False)
            self.menu_zoom.setMinimumWidth(scaled(200, value))

        def scale(pixels):
            return scaled(pixels, value)

        self.sidebar_scroll.setFixedWidth(scale(220))
        self.side_layout.setContentsMargins(scale(14), scale(18), scale(14), scale(4))
        self.side_layout.setSpacing(scale(4))
        self.logo_spacing.changeSize(0, scale(18))
        self.playlist_spacing.changeSize(0, scale(16))
        self.new_playlist_button.setFixedSize(scale(28), scale(28))
        self.new_playlist_wrapper.layout().setContentsMargins(0, scale(5), scale(6), 0)
        for button in self.side_action_buttons.values():
            button.setFixedSize(scale(38), scale(38))
        footer_layout = self.side_footer.layout()
        footer_layout.setContentsMargins(scale(6), scale(4), scale(6), scale(2))
        footer_layout.setSpacing(scale(8))
        self._refresh_side_icons(scale(22))
        self.content_layout.setContentsMargins(scale(16), scale(12), scale(16), 0)
        self.content_layout.setSpacing(scale(10))
        self.table.verticalHeader().setDefaultSectionSize(scale(32))
        self.table.horizontalHeader().set_zoom(value)
        self.artists_list.header().set_zoom(value)
        self.albums_grid.setIconSize(QSize(scale(150), scale(150)))
        self._fit_album_wall()
        QTimer.singleShot(0, self._fit_album_wall)
        if previous != value and self._view_key == "albums":
            self._refresh_albums()
        self.player_layout.setContentsMargins(0, scale(4), 0, scale(8))
        self.cover_label.setFixedSize(scale(56), scale(56))
        self.shuffle_button.setFixedSize(scale(76), scale(30))
        self.play_button.setFixedSize(scale(46), scale(46))
        for button in (self.prev_button, self.next_button):
            button.setFixedSize(scale(38), scale(38))
        for button in (self.prev_button, self.play_button, self.next_button):
            button.setIconSize(QSize(scale(16), scale(16)))
        self.repeat_button.setFixedSize(scale(76 if self._repeat == "None" else 96), scale(30))
        self.quick_add_button.setFixedSize(scale(38), scale(38))
        self.favorite_button.setFixedSize(scale(38), scale(38))
        self._refresh_transport_icons(scale(26))
        self.volume_icon.setPixmap(
            self.style().standardIcon(QStyle.SP_MediaVolume).pixmap(QSize(scale(18), scale(18)))
        )
        self.volume.setFixedWidth(scale(120))
        self.cover_spacing.changeSize(scale(6), 0)
        self.volume_spacing.changeSize(scale(16), 0)
        self.side_layout.invalidate()
        self.player_layout.itemAt(1).layout().invalidate()
        if previous != value:
            self._cancel_cover_animation()
            if self._current is not None:
                self.cover_label.setPixmap(
                    cover_pixmap(
                        self._current.path, self._current.album or self._current.title, scale(56)
                    )
                )

    def _view_state(self):
        group = None
        if self._group_track_ids is not None:
            group = tuple(sorted(self._group_track_ids))
        return (self._view_key, self._view_playlist, group, self.search.text())

    def _record_view_state(self):
        if self._navigating_history:
            return
        state = self._view_state()
        if self._view_history and self._view_history[-1] == state:
            return
        self._view_history.append(state)
        self._view_future.clear()

    def _apply_view(self, key):
        self._cancel_cover_animation()
        if key != "albums":
            self._cancel_album_covers()
        for nav_key, button in self._nav_buttons.items():
            button.setChecked(nav_key == key)
        self._view_playlist = None
        self._view_key = key
        self.playlists_list.clearSelection()
        self.views.setCurrentIndex({"albums": 1, "artists": 2}.get(key, 0))
        self.refresh_library()

    def show_view(self, key):
        if key != self._view_key or self._view_playlist is not None or self._group_track_ids:
            self._record_view_state()
        self._group_track_ids = None
        self._apply_view(key)

    def _apply_playlist(self, playlist_id):
        self._cancel_album_covers()
        self._view_playlist = playlist_id
        self._view_key = "playlist"
        self.views.setCurrentIndex(0)
        for button in self._nav_buttons.values():
            button.setChecked(False)
        self.refresh_library()

    def _restore_view_state(self, state):
        key, playlist_id, group, search = state
        self._navigating_history = True
        try:
            self._group_track_ids = set(group) if group is not None else None
            self.search.blockSignals(True)
            self.search.setText(search)
            self.search.blockSignals(False)
            if playlist_id is not None:
                self._apply_playlist(playlist_id)
            else:
                self._apply_view(key)
        finally:
            self._navigating_history = False

    def go_back(self):
        if not self._view_history:
            return
        self._view_future.append(self._view_state())
        self._restore_view_state(self._view_history.pop())

    def go_forward(self):
        if not self._view_future:
            return
        self._view_history.append(self._view_state())
        self._restore_view_state(self._view_future.pop())

    # ------------------------------------------------------------------ playlists

    def refresh_playlists(self):
        selected = self._view_playlist
        self.playlists_list.clear()
        for playlist in self.library.playlists(user_only=True):
            item = QListWidgetItem(f"{playlist['name']}  ({playlist['count']})")
            item.setData(Qt.UserRole, playlist["id"])
            item.setToolTip(playlist["name"])
            self.playlists_list.addItem(item)
            if playlist["id"] == selected:
                self.playlists_list.setCurrentItem(item)
        if selected is not None and self.playlists_list.currentItem() is None:
            self.show_view("tracks")
        elif selected is not None:
            self.refresh_library()

    def new_playlist(self, name=None):
        if name is None:
            name, ok = QInputDialog.getText(self, "New Playlist", "Playlist name:")
            if not ok or not name.strip():
                return None
        try:
            playlist_id = self.library.create_playlist(name)
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return None
        self.refresh_playlists()
        return playlist_id

    def show_playlist(self, playlist_id):
        if playlist_id != self._view_playlist:
            self._record_view_state()
        self._group_track_ids = None
        self._apply_playlist(playlist_id)

    def _playlist_menu(self, pos):
        item = self.playlists_list.itemAt(pos)
        menu = QMenu(self)
        menu.addAction("New Playlist…", self.new_playlist)
        if item is not None:
            playlist_id = item.data(Qt.UserRole)
            menu.addAction("Rename…", lambda: self._rename_playlist(playlist_id))
            menu.addAction("Delete", lambda: self._delete_playlist(playlist_id))
        menu.exec(self.playlists_list.viewport().mapToGlobal(pos))

    def _rename_playlist(self, playlist_id):
        name, ok = QInputDialog.getText(self, "Rename Playlist", "New name:")
        if ok and name.strip():
            self.library.rename_playlist(playlist_id, name.strip())
            self.refresh_playlists()

    def _delete_playlist(self, playlist_id):
        if not self._confirm_playlist_delete(playlist_id):
            return
        self.library.delete_playlist(playlist_id)
        if self._view_playlist == playlist_id:
            self.show_view("tracks")
        self.refresh_playlists()

    def _confirm_playlist_delete(self, playlist_id):
        """Return True only when the user confirms the deletion."""
        if not self.settings.value("playlists/confirm_delete", True, type=bool):
            return True
        name = next(
            (
                playlist["name"]
                for playlist in self.library.playlists()
                if playlist["id"] == playlist_id
            ),
            "this playlist",
        )
        dialog = QDialog(self)
        dialog.setWindowTitle("Delete Playlist")
        layout = QVBoxLayout(dialog)
        label = QLabel(f"Delete playlist '{name}'?")
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        note = QLabel("This removes the playlist only. Your tracks stay in the library.")
        note.setWordWrap(True)
        layout.addWidget(note)
        dont_ask = QCheckBox("Don't ask me again.")
        layout.addWidget(dont_ask)
        buttons = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No)
        buttons.button(QDialogButtonBox.No).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        accepted = dialog.exec() == QDialog.Accepted
        skip_confirmation = dont_ask.isChecked()
        dialog.deleteLater()
        if accepted and skip_confirmation:
            self.settings.setValue("playlists/confirm_delete", False)
        return accepted

    def show_settings(self, *, display=False):
        self.settings_dialog = dialog = SettingsDialog(
            self.settings,
            self,
            library_actions=(
                ("Add Folder…", self.add_folder),
                ("Add Files…", self.add_files),
                ("Rescan Folders and Files", self.rescan),
                ("Manage Excluded Files…", self._show_excluded_files),
                ("Reset All ‘Don’t Ask Again’ Prompts", self._reset_confirmation_prompts),
            ),
        )
        if display:
            dialog.tabs.setCurrentIndex(dialog.display_tab)
        dialog.zoom_changed.connect(self._apply_zoom)
        if dialog.exec():
            self.scrobbler.configure(
                self.settings.value("listenbrainz/token", ""),
                self.settings.value("listenbrainz/enabled", True, type=bool),
            )
            self._apply_background_settings()
            self._dj_preferences = dj_preferences(self.settings)
            self._apply_output_volume()
            self._apply_zoom(display_zoom(self.settings))
        self.settings_dialog = None
        dialog.deleteLater()

    def _apply_background_settings(self):
        self.table.configure_background(
            self.settings.value("library/background_enabled", False, type=bool),
            self.settings.value("library/background_size", 100, type=int),
            self.settings.value("library/background_opacity", 30, type=int),
        )
        self._update_track_background()

    def _update_track_background(self, animate=False):
        if self._current is not None:
            image = cover_source(self._current.path, self._current.album or self._current.title)
            self.table.set_background_source(image)
            if animate:
                self._animate_track_cover(image)

    def _animate_track_cover(self, image):
        self._cancel_cover_animation()
        if not self.table.background_enabled or self.views.currentIndex() != 0:
            return
        parent = self.centralWidget()
        start = self.cover_label.geometry()
        start.moveTopLeft(self.cover_label.mapTo(parent, QPoint(0, 0)))
        target = self.table.background_rectangle()
        target.moveTopLeft(self.table.viewport().mapTo(parent, target.topLeft()))
        if target.width() < 1 or target.height() < 1:
            return

        floating = QLabel(parent)
        floating.setPixmap(QPixmap.fromImage(image))
        floating.setScaledContents(True)
        floating.setGeometry(start)
        floating.setAttribute(Qt.WA_TransparentForMouseEvents)
        effect = QGraphicsOpacityEffect(floating)
        floating.setGraphicsEffect(effect)
        floating.show()
        floating.raise_()

        geometry = QPropertyAnimation(floating, b"geometry", self)
        geometry.setDuration(550)
        geometry.setStartValue(start)
        geometry.setEndValue(target)
        geometry.setEasingCurve(QEasingCurve.InOutCubic)
        opacity = QPropertyAnimation(effect, b"opacity", self)
        opacity.setDuration(550)
        opacity.setStartValue(1.0)
        opacity.setKeyValueAt(0.75, 1.0)
        opacity.setEndValue(0.0)
        self._cover_animation = QParallelAnimationGroup(self)
        self._cover_animation.addAnimation(geometry)
        self._cover_animation.addAnimation(opacity)
        self._floating_cover = floating
        self._cover_animation.finished.connect(self._finish_cover_animation)
        self._cover_animation.start()

    def _finish_cover_animation(self):
        if self._floating_cover is not None:
            self._floating_cover.deleteLater()
        self._floating_cover = None
        self._cover_animation = None

    def _cancel_cover_animation(self):
        if self._cover_animation is not None:
            self._cover_animation.stop()
            self._finish_cover_animation()

    def _start_album_cover_workers(self):
        size = self.albums_grid.iconSize().width()
        for path, name in list(self._album_cover_pending.items()):
            self._cover_pool.start(
                AlbumCoverWorker(self._bridge, self._album_cover_generation, path, name, size)
            )

    def _cancel_album_covers(self):
        self._cover_pool.clear()
        self._album_cover_generation += 1

    def _refresh_albums(self):
        size = self.albums_grid.iconSize().width()
        signature = (
            size,
            tuple(
                (track.id, track.path, track.album, track.album_artist or track.artist)
                for track in self.model.tracks
            ),
        )
        if signature == self._albums_signature and self.albums_grid.count():
            self._start_album_cover_workers()
            self._fit_album_wall()
            return
        self._albums_signature = signature
        self._cancel_album_covers()
        self._album_cover_items = {}
        self._album_cover_pending = {}
        albums = {}
        for track in self.model.tracks:
            key = (track.album, track.album_artist or track.artist)
            albums.setdefault(key, []).append(track)
        self.albums_grid.setUpdatesEnabled(False)
        try:
            self.albums_grid.clear()
            for (album, artist), tracks in sorted(
                albums.items(), key=lambda item: (item[0][0] or "Unknown Album").lower()
            ):
                track = tracks[0]
                name = album or "Unknown Album"
                artist_name = artist or "Unknown Artist"
                query = f"{tag_query('album', album, exact=True)} {tag_query('albumcredit', artist, exact=True)}"
                item = QListWidgetItem(f"{name}\n{artist_name}")
                item.setData(Qt.UserRole, query)
                item.setData(GROUP_TRACK_IDS, [track.id for track in tracks])
                item.setTextAlignment(Qt.AlignHCenter)
                item.setToolTip(track.path)
                self.albums_grid.addItem(item)
                self._album_cover_items.setdefault(track.path, []).append(item)
                self._album_cover_pending[track.path] = name
        finally:
            self.albums_grid.setUpdatesEnabled(True)
        self._start_album_cover_workers()
        self._fit_album_wall()

    def _on_album_cover(self, generation, path, image):
        if generation != self._album_cover_generation:
            return
        self._album_cover_pending.pop(path, None)
        icon = QIcon(QPixmap.fromImage(image))
        for item in self._album_cover_items.get(path, []):
            item.setIcon(icon)

    def _refresh_artists(self):
        self.artists_list.clear()
        artists = {}
        for track in self.model.tracks:
            artists.setdefault(track.artist, []).append(track.id)
        self.artists_list.setSortingEnabled(False)
        for artist, track_ids in artists.items():
            item = LibraryGroupItem([artist or "Unknown Artist"])
            item.setData(1, Qt.DisplayRole, len(track_ids))
            item.setData(0, Qt.UserRole, tag_query("artist", artist, exact=True))
            item.setData(0, GROUP_TRACK_IDS, track_ids)
            self.artists_list.addTopLevelItem(item)
        self.artists_list.setSortingEnabled(True)

    def _album_activated(self, item):
        self._filter_to_tracks(item.data(GROUP_TRACK_IDS))

    def _artist_activated(self, item):
        self._filter_to_tracks(item.data(0, GROUP_TRACK_IDS))

    def _filter_to_tracks(self, track_ids):
        self._record_view_state()
        self._group_track_ids = set(track_ids or [])
        self._apply_view("tracks")

    def _build_player_bar(self):
        bar = QVBoxLayout()
        bar.setContentsMargins(0, 4, 0, 8)

        seek_row = QHBoxLayout()
        self.time_label = QLabel("0:00")
        self.duration_label = QLabel("0:00")
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek.sliderReleased.connect(self._seek_released)
        seek_row.addWidget(self.time_label)
        seek_row.addWidget(self.seek, 1)
        seek_row.addWidget(self.duration_label)
        bar.addLayout(seek_row)

        controls = QHBoxLayout()
        now_playing = QVBoxLayout()
        now_playing.setSpacing(2)
        now_top = QHBoxLayout()
        self.cover_label = QLabel()
        self.cover_label.setFixedSize(56, 56)
        self.cover_label.setObjectName("nowPlayingCover")
        self.cover_label.setScaledContents(True)
        now_top.addWidget(self.cover_label)
        now_top.addSpacing(6)
        self.cover_spacing = now_top.itemAt(now_top.count() - 1)

        self.title_label = QLabel("Nothing playing")
        self.title_label.setObjectName("nowPlayingTitle")
        self.artist_label = QLabel("")
        self.artist_label.setObjectName("nowPlayingArtist")
        self.track_totals = QLabel()
        self.track_totals.setObjectName("trackTotals")
        self.track_totals.setWordWrap(True)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        for label in (self.title_label, self.artist_label, self.track_totals):
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            titles.addWidget(label)
        now_top.addLayout(titles, 1)
        now_playing.addLayout(now_top)
        controls.addLayout(now_playing, 1)

        style = self.style()
        transport = QVBoxLayout()
        transport.setSpacing(2)
        transport_row = QHBoxLayout()
        transport_row.setSpacing(6)

        self.quick_add_button = QPushButton()
        self.quick_add_button.setObjectName("quickAddButton")
        self.quick_add_button.setToolTip("Add current track to playlist")
        self.quick_add_button.setFixedSize(38, 38)
        self.quick_add_button.setIconSize(QSize(26, 26))
        self.quick_add_button.setCheckable(True)
        self.quick_add_button.clicked.connect(self._show_quick_add_playlist)
        transport_row.addWidget(self.quick_add_button)

        self.shuffle_button = QPushButton("Shuffle")
        self.shuffle_button.setObjectName("transportToggle")
        self.shuffle_button.setToolTip("Shuffle")
        self.shuffle_button.setFixedSize(76, 30)
        self.shuffle_button.setCheckable(True)
        self.shuffle_button.toggled.connect(self._shuffle_toggled)
        transport_row.addWidget(self.shuffle_button)

        self.prev_button = QPushButton(style.standardIcon(QStyle.SP_MediaSkipBackward), "")
        self.play_button = QPushButton(style.standardIcon(QStyle.SP_MediaPlay), "")
        self.play_button.setObjectName("playButton")
        self.next_button = QPushButton(style.standardIcon(QStyle.SP_MediaSkipForward), "")
        self.prev_button.setObjectName("transportButton")
        self.next_button.setObjectName("transportButton")
        self.prev_button.clicked.connect(self.previous_track)
        self.play_button.clicked.connect(self.play_pause)
        self.next_button.clicked.connect(self.next_track)
        self.play_button.setFixedSize(46, 46)
        for b in (self.prev_button, self.next_button):
            b.setFixedSize(38, 38)
        for b in (self.prev_button, self.play_button, self.next_button):
            transport_row.addWidget(b)

        self.repeat_button = QPushButton("Repeat")
        self.repeat_button.setObjectName("transportToggle")
        self.repeat_button.setFixedSize(76, 30)
        self.repeat_button.setCheckable(True)
        self.repeat_button.setToolTip("Repeat: Off")
        self.repeat_button.clicked.connect(self._cycle_repeat)
        transport_row.addWidget(self.repeat_button)

        self.favorite_button = QPushButton()
        self.favorite_button.setObjectName("favoriteButton")
        self.favorite_button.setToolTip("Add current track to Favorites")
        self.favorite_button.setFixedSize(38, 38)
        self.favorite_button.setIconSize(QSize(26, 26))
        self.favorite_button.setCheckable(True)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        transport_row.addWidget(self.favorite_button)
        if hasattr(self, "_refresh_transport_icons"):
            self._refresh_transport_icons()
        transport.addLayout(transport_row)
        controls.addLayout(transport)

        feedback = getattr(self, "playlist_feedback", None)
        if feedback is None:
            feedback = self.playlist_feedback = QLabel()
            feedback.setObjectName("playlistFeedback")
            feedback.setWordWrap(True)
        feedback.setAlignment(Qt.AlignCenter)
        feedback.setMinimumWidth(0)
        feedback.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        right_layout = QHBoxLayout()
        right_layout.setSpacing(0)
        right_layout.addWidget(feedback, 1)
        right_layout.addSpacing(16)
        self.volume_spacing = right_layout.itemAt(right_layout.count() - 1)
        self.volume_icon = volume_icon = QLabel()
        volume_icon.setPixmap(style.standardIcon(QStyle.SP_MediaVolume).pixmap(QSize(18, 18)))
        right_layout.addWidget(volume_icon)
        right_layout.addSpacing(6)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(120)
        self.volume.valueChanged.connect(self._volume_changed)
        right_layout.addWidget(self.volume)
        controls.addLayout(right_layout, 1)
        bar.addLayout(controls)
        return bar

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self.app.windowIcon())
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        menu.addAction("Show/Hide", self.toggle_visible)
        menu.addSeparator()
        menu.addAction("Play/Pause", self.play_pause)
        menu.addAction("Next", self.next_track)
        menu.addAction("Previous", self.previous_track)
        menu.addSeparator()
        menu.addAction("Quit", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: (
                self.toggle_visible()
                if reason == QSystemTrayIcon.ActivationReason.Trigger
                else None
            )
        )
        self.tray.show()

    # ------------------------------------------------------------------ events

    def _wire_events(self):
        self._bridge = _Bridge()
        self._bridge.player_event.connect(self._on_player_event)
        self._bridge.mpris_action.connect(self._on_mpris_action)
        self._bridge.announcement_ready.connect(self._on_announcement_ready)
        self._bridge.album_cover_ready.connect(self._on_album_cover)
        self._bridge.reveal_failed.connect(self._open_track_folder)
        self.player.on_event = lambda name, value: self._bridge.player_event.emit(name, value)
        self.scrobbler.on_status = lambda msg: self._bridge.player_event.emit("status", msg)
        self.mpris.callbacks = {
            "play": lambda: self._bridge.mpris_action.emit("play", None),
            "pause": lambda: self._bridge.mpris_action.emit("pause", None),
            "play_pause": lambda: self._bridge.mpris_action.emit("play_pause", None),
            "next": lambda: self._bridge.mpris_action.emit("next", None),
            "previous": lambda: self._bridge.mpris_action.emit("previous", None),
            "stop": lambda: self._bridge.mpris_action.emit("stop", None),
            "quit": lambda: self._bridge.mpris_action.emit("quit", None),
            "raise_": lambda: self._bridge.mpris_action.emit("raise", None),
            "seek": lambda us: self._bridge.mpris_action.emit("seek_relative", us),
            "set_position": lambda us: self._bridge.mpris_action.emit("seek", us),
            "open_uri": lambda uri: self._bridge.mpris_action.emit("open_uri", uri),
            "set_volume": lambda v: self._bridge.mpris_action.emit("volume", v),
            "set_shuffle": lambda s: self._bridge.mpris_action.emit("shuffle", s),
            "get_position": lambda: int(self.player.position * 1_000_000),
        }

    def _on_player_event(self, name, value):
        if name == "position":
            if not self._seeking:
                duration = max(self.player.duration, 1.0)
                self.seek.blockSignals(True)
                self.seek.setValue(int(float(value) / duration * 1000))
                self.seek.blockSignals(False)
                self.time_label.setText(format_duration(float(value)))
            self._maybe_start_transition(float(value))
        elif name == "duration":
            self.duration_label.setText(format_duration(float(value)))
        elif name == "state":
            self._on_state_changed(str(value))
        elif name == "error":
            self._show_status(f"Playback error: {value}", 8000)
        elif name == "status":
            self._show_playlist_feedback(str(value))

    def _on_state_changed(self, state):
        playing = state == "playing"
        self.play_button.setIcon(
            self.style().standardIcon(QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay)
        )
        status = {"playing": "Playing", "paused": "Paused"}.get(state, "Stopped")
        if status == "Stopped" and self._deferred_track is not None:
            self.mpris.clear_metadata()
        self.mpris.update_playback_status(status)
        if state == "ended":
            self._record_play()
            self.scrobbler.track_stopped()
            if self._repeat != "One" and self._transition and not self._announcement_speaking:
                self._begin_announcement(self._transition["items"], already_ducked=True)
            self.next_track(automatic=True)

    def _on_mpris_action(self, action, value):
        if action == "play_pause":
            self.play_pause()
        elif action == "play":
            self.play_pause(force_play=True)
        elif action == "pause":
            if self._current and not self.player.paused:
                self.play_pause()
        elif action == "next":
            self.next_track()
        elif action == "previous":
            self.previous_track()
        elif action == "stop":
            self._record_play()
            self.scrobbler.track_stopped()
            self.player.stop()
        elif action == "quit":
            self.quit_app()
        elif action == "raise":
            self.showNormal()
            self.raise_()
            self.activateWindow()
        elif action == "seek":
            self._seek_to(float(value) / 1_000_000)
        elif action == "seek_relative":
            # MPRIS Seek is a relative offset; SetPosition is absolute.
            self._seek_to(self.player.position + float(value) / 1_000_000)
        elif action == "volume":
            self.volume.setValue(round(float(value) * 100))
        elif action == "shuffle":
            self.shuffle_button.setChecked(bool(value))
        elif action == "open_uri":
            from urllib.parse import unquote, urlparse

            path = unquote(urlparse(str(value)).path)
            if Path(path).is_file():
                self.play_path(path)

    def _on_control_command(self, command):
        """Commands from the MCP server via the local control socket."""
        action = command.get("action")
        if action == "ping":
            return
        if action == "refresh_playlists":
            self.refresh_playlists()
        elif action in ("queue_announcement", "queue_announcements"):
            entries = command["entries"] if action == "queue_announcements" else [command]
            for entry in entries:
                track_id = entry["track_id"]
                text = entry["text"].strip()
                if not text or self.library.get(track_id) is None:
                    return {"error": f"Invalid announcement for track {track_id}"}
            results = []
            for entry in entries:
                track_id = entry["track_id"]
                text = entry["text"].strip()
                item = {
                    "track_id": track_id,
                    "text": text,
                    "token": (
                        self._synthesis_generation,
                        self._track_synthesis_generations.get(track_id, 0),
                        uuid4().hex,
                    ),
                }
                self._pending_announcements.setdefault(track_id, []).append(item)
                self._synthesis_backlog.append(item)
                self._start_submitted_synthesis(item)
                results.append({"queued_for_track": track_id, "text": text, "one_shot": True})
            return {"announcements": results} if action == "queue_announcements" else results[0]
        elif action == "announcement_status":
            queued = self._queued_announcement_items()
            return {
                "pending_count": len(queued) + len(self._announcement_items),
                "queued_track_ids": sorted(
                    {
                        item["track_id"]
                        for item in queued + self._announcement_items
                        if item["track_id"] is not None
                    }
                ),
                "preparing": bool(self._synthesis_backlog or self._preparing_track_id is not None),
                "deferred_track_id": self._deferred_track.id if self._deferred_track else None,
                "speaking": self._announcement_speaking,
            }
        elif action == "clear_announcements":
            return {"cleared": self._clear_queued_announcements(command.get("track_id"))}
        elif action == "play_announcement":
            self._announcement_backlog.append(
                {
                    "track_id": None,
                    "wav": command.get("wav", ""),
                    "duration": command.get("duration", 0.0),
                }
            )
            self._start_next_queued_announcement()
        elif action == "play_playlist":
            playlist_id = command.get("playlist_id")
            playlist = next(
                (
                    item
                    for item in self.library.playlists(include_ownership=True)
                    if item["id"] == playlist_id
                ),
                None,
            )
            if playlist is None:
                return {"error": f"Unknown playlist ID: {playlist_id}"}
            tracks = self.library.playlist_tracks(playlist_id)
            if not tracks:
                return {"error": f"Playlist is empty: {playlist_id}"}
            if not playlist["owned_by_mcp"]:
                self.show_playlist(playlist_id)
            if command.get("shuffle"):
                self.shuffle_button.setChecked(True)
            return self.play_track(tracks[0], queue=tracks, report_error=True)
        elif action == "play_tracks":
            tracks = [self.library.get(tid) for tid in command.get("track_ids", [])]
            tracks = [t for t in tracks if t is not None]
            if tracks:
                self.play_track(tracks[0], queue=tracks)

    def _record_play(self):
        """Count a listen once it qualifies (same rule as scrobbling)."""
        current = self._play_started
        self._play_started = None
        if not current:
            return
        track, started = current
        if (
            track.id
            and qualifies_for_scrobble(time.monotonic() - started, track.duration or 0)
            and self.library.record_play(track.id, path=track.path)
        ):
            self.refresh_library(preserve_selection=True)

    # ------------------------------------------------------------------ library

    def _advanced_search(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Advanced Search")
        layout = QVBoxLayout(dialog)
        example = QLabel("Advanced Syntax Search.")
        example.setWordWrap(True)
        layout.addWidget(example)
        form = QFormLayout()
        fields = {}
        for field, label in (
            ("title", "Title"),
            ("artist", "Artist"),
            ("album", "Album"),
            ("albumartist", "Album Artist"),
            ("date", "Date"),
            ("genre", "Genre"),
            ("track", "Track Number"),
        ):
            fields[field] = QLineEdit()
            form.addRow(label, fields[field])
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            query = " ".join(
                tag_query(field, entry.text().strip())
                for field, entry in fields.items()
                if entry.text().strip()
            )
            self.search.setText(query)
        dialog.deleteLater()

    def refresh_library(self, *, preserve_selection=False):
        if preserve_selection:
            view = self.views.currentWidget()
            selected = view.selectionModel().selectedRows()
            selection_keys = (
                {row.data(Qt.UserRole) for row in selected} if len(selected) > 1 else set()
            )
        if self._view_playlist is not None:
            tracks = self.library.playlist_tracks(self._view_playlist)
        elif self._view_key == "favorites":
            tracks = self.library.favorite_tracks()
        elif self._view_key == "recent":
            tracks = [row["track"] for row in self.library.recent_plays()]
        elif self._view_key == "top":
            tracks = [row["track"] for row in self.library.top_tracks(100, first_to_count=True)]
        elif self._view_key == "least":
            tracks = self.library.least_played_tracks(100)
        else:
            tracks = self.library.tracks()
        if self._group_track_ids is not None:
            tracks = [track for track in tracks if track.id in self._group_track_ids]
        search = self.search.text().strip()
        needs_import = not tracks and self._view_key == "tracks" and self._group_track_ids is None
        if search:
            tracks = list(filter(track_filter(search), tracks))
        sort = self._track_sorts.get(self._view_playlist or self._view_key)
        self.model.set_tracks(tracks, self.library.play_counts(), sort)
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(sort is not None)
        header.setSortIndicator(*(sort or (-1, Qt.AscendingOrder)))
        total = format_duration(sum(t.duration for t in tracks))
        self.track_totals.setText(f"{len(tracks)} tracks · {total}")
        self.import_button.setVisible(needs_import)
        empty_text = {
            "favorites": "No favorites yet. Play a track and use the heart button.",
            "recent": "No recent plays yet.",
            "top": "No qualified plays yet.",
            "least": "No tracks in the library.",
        }.get(self._view_key, "No tracks to show.")
        self.empty_label.setText("No tracks match your search." if search else empty_text)
        self.empty_label.setVisible(not tracks)
        if self._view_key == "albums":
            self._refresh_albums()
        elif self._view_key == "artists":
            self._refresh_artists()
        if preserve_selection and selection_keys:
            selection = QItemSelection()
            model = view.model()
            for row in range(model.rowCount()):
                index = model.index(row, 0)
                if index.data(Qt.UserRole) in selection_keys:
                    selection.select(index, index)
            view.selectionModel().select(
                selection, QItemSelectionModel.Select | QItemSelectionModel.Rows
            )

    def _sort_tracks(self, column):
        key = self._view_playlist or self._view_key
        current = self._track_sorts.get(key)
        order = Qt.DescendingOrder if current == (column, Qt.AscendingOrder) else Qt.AscendingOrder
        self._track_sorts[key] = (column, order)
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(column, order)
        self.model.sort(column, order)

    def _reset_track_order(self):
        self._track_sorts.pop(self._view_playlist or self._view_key, None)
        self.refresh_library()

    def add_to_library(self):
        dialog = _LibrarySourceDialog(self, str(Path.home()))
        if dialog.exec() == QDialog.Accepted and dialog.selected_path():
            self._start_scan([dialog.selected_path()])
        dialog.deleteLater()

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add music folder", str(Path.home()))
        if folder:
            self._start_scan([folder])

    def add_files(self):
        extensions = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(
            self, "Add music files", str(Path.home()), f"Audio files ({extensions})"
        )
        if files:
            self._start_scan(files)

    def _show_excluded_files(self):
        dialog = QDialog(self.settings_dialog)
        dialog.setWindowTitle("Excluded Files")
        dialog.resize(scaled(650, self._zoom), scaled(380, self._zoom))
        layout = QVBoxLayout(dialog)
        description = QLabel("Allow selected files to be imported again on the next scan.")
        description.setWordWrap(True)
        layout.addWidget(description)
        files = QListWidget()
        files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        files.setTextElideMode(Qt.ElideNone)
        paths = self.library.excluded_paths()
        files.addItems(paths)
        layout.addWidget(files)
        if not paths:
            description.setText("No files are excluded from import.")
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        restore = buttons.addButton("Allow Selected", QDialogButtonBox.ActionRole)
        restore.setEnabled(False)
        files.itemSelectionChanged.connect(lambda: restore.setEnabled(bool(files.selectedItems())))

        def allow_selected():
            selected = files.selectedItems()
            self.library.allow_reimport(item.text() for item in selected)
            for item in selected:
                files.takeItem(files.row(item))
            if not files.count():
                description.setText("No files are excluded from import.")

        restore.clicked.connect(allow_selected)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    def _reset_confirmation_prompts(self):
        self.settings.setValue("library/confirm_remove", True)
        self.settings.setValue("library/prevent_reimport", False)
        self.settings.setValue("playlists/confirm_delete", True)
        QMessageBox.information(self.settings_dialog, APP_NAME, "Confirmation prompts restored.")

    def rescan(self):
        sources = self.library.sources()
        if sources:
            self._start_scan(sources)
        else:
            self.add_to_library()

    def _start_scan(self, roots):
        if self._scan_worker and self._scan_worker.isRunning():
            self._show_status("A scan is already running.", 5000)
            return
        self._scan_worker = ScanWorker(self.library, roots, self)
        self._scan_worker.progressed.connect(self._scan_progress)
        self._scan_worker.finished_scan.connect(self._scan_finished)
        self._scan_worker.start()

    def _scan_progress(self, done, total, path):
        message = f"Scanning {done}/{total}"
        if path:
            message += f": {Path(path).name}"
        self._show_status(message)

    def _scan_finished(self, added, updated):
        self.refresh_library()
        self._show_status(f"Scan complete: {added} added, {updated} updated.", 8000)

    # ------------------------------------------------------------------ playback

    def _row_activated(self, index):
        track = self.model.track_at(index.row())
        if track:
            self.play_track(track, queue=self.model.tracks)

    def play_track(self, track, queue=None, record_history=True, *, report_error=False):
        if queue is not None:
            self._deferred_track = None
            self._queue = list(queue)
        elif track not in self._queue:
            self._queue = self.model.tracks
        if record_history and self._current is not None and self._current.path != track.path:
            self._playback_history.append(self._current)
            self._playback_future.clear()
        self._current = track
        self._update_favorite_button()
        self._restart_deadline = 0
        self._record_play()
        self._play_started = (track, time.monotonic())
        self.scrobbler.track_stopped()
        if (
            self._transition
            and not self._announcement_speaking
            and self._transition["track_id"] != track.id
        ):
            self._cancel_transition()
        if self._defer_track_start(track):
            return {"state": "waiting_for_announcement"}
        try:
            self.player.play(track.path)
        except Exception as exc:
            self._play_started = None
            if report_error:
                return {"error": str(exc)}
            QMessageBox.warning(self, APP_NAME, f"Could not play {track.path}:\n{exc}")
            return
        self._trigger_queued_announcements(track)
        self.title_label.setText(track.title)
        self.artist_label.setText(" · ".join(x for x in (track.artist, track.album) if x))
        self.cover_label.setPixmap(
            cover_pixmap(track.path, track.album or track.title, self.cover_label.width())
        )
        self._update_track_background(animate=True)
        self.setWindowTitle(f"{track.title} — {APP_NAME}")
        self.tray.setToolTip(f"{track.title} — {track.artist}")
        self.duration_label.setText(format_duration(track.duration))
        self.scrobbler.track_started(track)
        self.mpris.update_metadata(track.id, track, track.path)
        if len(self.table.selectionModel().selectedRows()) <= 1:
            self.table.clearSelection()
            for row, item in enumerate(self.model.tracks):
                if item.path == track.path:
                    self.table.selectRow(row)
                    break
        return {"state": "started"}

    def play_path(self, path):
        try:
            tags = read_tags(path)
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not read {path}:\n{exc}")
            return
        track = Track(id=0, path=path, **tags.editable(), duration=tags.duration)
        self.play_track(track, queue=[track])

    # ------------------------------------------------- queued DJ announcements

    @staticmethod
    def _announcement_ramp_seconds(speech_duration):
        return min(3.0, max(0.75, speech_duration * 0.25))

    def _synthesize_announcements(self, items, transition, prequeue=False):
        ready = []
        for item in items:
            try:
                _engine, wav, duration = synthesize_announcement(item["text"])
            except Exception as exc:
                log.warning("Queued announcement failed: %s", exc)
                continue
            ready.append({"track_id": item["track_id"], "wav": wav, "duration": duration})
        self._bridge.announcement_ready.emit(
            {
                "items": ready,
                "track_id": items[0]["track_id"],
                "transition": transition,
                "prequeue": prequeue,
            }
        )

    def _track_synthesis_pending(self, track_id):
        if self._pending_announcements.get(track_id):
            return True
        return any(item["track_id"] == track_id for item in self._synthesis_backlog)

    def _defer_track_start(self, track):
        if self._deferred_track is not None or self._transition or self._announcement_active:
            return False
        ready = self._ready_announcements.get(track.id, [])
        prepared = self._prepared_transition
        if prepared and prepared["track_id"] == track.id:
            ready = prepared["items"]
        pending = self._track_synthesis_pending(track.id)
        if not ready and not pending:
            return False
        self._deferred_track = track
        self._play_started = None
        if self.mpris.playback_status == "Stopped":
            self.mpris.clear_metadata()
        if pending:
            self._show_status("Preparing DJ announcement before playback…")
            return True
        if prepared:
            self._prepared_transition = None
        else:
            self._ready_announcements.pop(track.id, None)
        self._begin_announcement(ready)
        return True

    def _start_deferred_track(self):
        track = self._deferred_track
        self._deferred_track = None
        if track is not None:
            self.play_track(track)

    def _start_submitted_synthesis(self, item=None):
        if self._synthesis_process is not None:
            if item is not None:
                self._synthesis_jobs.put(item)
            return
        if not self._synthesis_backlog:
            return
        from ..tts_worker import serve

        context = multiprocessing.get_context("spawn")
        self._synthesis_jobs = context.Queue()
        self._synthesis_results, writer = context.Pipe(duplex=False)
        self._synthesis_process = context.Process(
            target=serve,
            args=(self._synthesis_jobs, writer),
            daemon=True,
        )
        self._synthesis_process.start()
        writer.close()
        for queued in self._synthesis_backlog:
            self._synthesis_jobs.put(queued)
        self._synthesis_active = True
        self._synthesis_notifier = QSocketNotifier(
            self._synthesis_results.fileno(),
            QSocketNotifier.Read,
            self,
        )
        self._synthesis_notifier.activated.connect(self._read_synthesis_results)
        self._synthesis_notifier.setEnabled(True)

    def _complete_synthesis_item(self, completed):
        token = completed["token"]
        self._synthesis_backlog = [
            item for item in self._synthesis_backlog if item["token"] != token
        ]
        track_id = completed["track_id"]
        pending = self._pending_announcements.get(track_id, [])
        pending = [item for item in pending if item["token"] != token]
        if pending:
            self._pending_announcements[track_id] = pending
        else:
            self._pending_announcements.pop(track_id, None)

    def _read_synthesis_results(self):
        connection = self._synthesis_results
        while connection is not None and connection.poll():
            payload = connection.recv()
            if payload.get("worker_done"):
                self._close_synthesis_worker()
                if self._synthesis_backlog:
                    self._start_submitted_synthesis()
                return
            item = payload["item"]
            ready = []
            if "wav" in payload:
                ready = [
                    {
                        "track_id": item["track_id"],
                        "wav": payload["wav"],
                        "duration": payload["duration"],
                    }
                ]
            else:
                log.warning("Queued announcement failed: %s", payload["error"])
            self._on_announcement_ready(
                {
                    "items": ready,
                    "track_id": item["track_id"],
                    "transition": False,
                    "prequeue": item["token"],
                }
            )

    def _close_synthesis_worker(self):
        if self._synthesis_notifier is not None:
            self._synthesis_notifier.setEnabled(False)
            self._synthesis_notifier.deleteLater()
        if self._synthesis_results is not None:
            self._synthesis_results.close()
        if self._synthesis_jobs is not None:
            self._synthesis_jobs.close()
        if self._synthesis_process is not None:
            self._synthesis_process.join(timeout=1)
            if self._synthesis_process.is_alive():
                self._synthesis_process.terminate()
                self._synthesis_process.join()
        self._synthesis_notifier = None
        self._synthesis_results = None
        self._synthesis_jobs = None
        self._synthesis_process = None
        self._synthesis_active = False
        release_reverb()

    def _trigger_queued_announcements(self, track):
        if self._transition:
            if self._transition["track_id"] == track.id and not self._announcement_speaking:
                self._begin_announcement(self._transition["items"], already_ducked=True)
            return
        if self._announcement_speaking or self._announcement_active:
            return
        if self._prepared_transition and self._prepared_transition["track_id"] == track.id:
            self._transition = self._prepared_transition
            self._prepared_transition = None
            self._begin_announcement(self._transition["items"])
            return
        items = self._ready_announcements.pop(track.id, [])
        if items:
            self._begin_announcement(items)
        self._prepare_next_announcement()

    def _next_sequential_track(self):
        if self._repeat == "One" or self._shuffle or self._current is None:
            return None
        index = self._queue_index()
        if index is None:
            return None
        if index + 1 < len(self._queue):
            return self._queue[index + 1]
        if self._repeat == "All":
            return self._queue[0]
        return None

    def _prepare_next_announcement(self):
        if self._prepared_transition or self._transition:
            return
        track = self._next_sequential_track()
        if track is None:
            return
        items = self._ready_announcements.pop(track.id, [])
        if not items:
            return
        self._prepared_transition = {
            "track_id": track.id,
            "items": items,
            "duration": sum(item["duration"] for item in items),
        }
        self._maybe_start_transition(self.player.position)

    def _start_next_queued_announcement(self):
        if self._announcement_active or not self._announcement_backlog:
            return
        first = self._announcement_backlog.pop(0)
        ready = "wav" in first
        items = [first]
        while self._announcement_backlog and ("wav" in self._announcement_backlog[0]) == ready:
            items.append(self._announcement_backlog.pop(0))
        self._announcement_active = True
        if ready:
            self._begin_announcement(items)
            return
        threading.Thread(
            target=self._synthesize_announcements,
            args=(items, False),
            daemon=True,
        ).start()

    def _on_announcement_ready(self, payload):
        items = payload["items"]
        if payload.get("prequeue"):
            track_id = payload["track_id"]
            token = payload["prequeue"]
            if token[:2] != (
                self._synthesis_generation,
                self._track_synthesis_generations.get(track_id, 0),
            ):
                items = []
            self._complete_synthesis_item({"track_id": track_id, "token": token})
            if items:
                self._ready_announcements.setdefault(track_id, []).extend(items)
            if (
                self._deferred_track
                and self._deferred_track.id == track_id
                and not self._track_synthesis_pending(track_id)
            ):
                ready = self._ready_announcements.pop(track_id, [])
                if ready:
                    self._begin_announcement(ready)
                else:
                    self._start_deferred_track()
            else:
                self._prepare_next_announcement()
            return
        if payload["transition"]:
            track_id = payload["track_id"]
            if self._preparing_track_id != track_id:
                return
            self._preparing_track_id = None
            if items:
                self._prepared_transition = {
                    "track_id": track_id,
                    "items": items,
                    "duration": sum(item["duration"] for item in items),
                }
                self._maybe_start_transition(self.player.position)
            return
        if not items:
            self._announcement_active = False
            self._start_next_queued_announcement()
            self._prepare_next_announcement()
            return
        self._begin_announcement(items)

    def _maybe_start_transition(self, position):
        prepared = self._prepared_transition
        if not prepared or self._announcement_active or self._current is None:
            return
        duration = self.player.duration
        if duration <= 0:
            return
        ramp = self._announcement_ramp_seconds(prepared["duration"])
        remaining = duration - position
        if remaining > ramp:
            return
        self._transition = prepared
        self._prepared_transition = None
        self._announcement_active = True
        self._ramp_duck(1.0, ramp)

    def _begin_announcement(self, items, already_ducked=False):
        self._announcement_active = True
        self._announcement_speaking = True
        self._announcement_items = list(items)
        duration = sum(item["duration"] for item in items)
        ramp = self._announcement_ramp_seconds(duration)
        self._announcement_ramp_duration = ramp
        if already_ducked:
            self._ramp_duck(1.0, 0)
            self._speak_next_announcement()
        else:
            self._ramp_duck(1.0, ramp, self._speak_next_announcement)

    def _speak_next_announcement(self):
        if not self._announcement_items:
            self._ramp_duck(0.0, self._announcement_ramp_duration, self._complete_announcement)
            return
        item = self._announcement_items.pop(0)
        play_wav(item["wav"], volume=self._dj_preferences["voice_volume"])
        QTimer.singleShot(
            int((item["duration"] + 0.35) * 1000),
            self._finish_queued_announcement,
        )

    def _finish_queued_announcement(self):
        self._speak_next_announcement()

    def _complete_announcement(self):
        self._announcement_active = False
        self._announcement_speaking = False
        self._announcement_items = []
        self._transition = None
        if self._deferred_track is not None:
            self._start_deferred_track()
            return
        if self._current is not None:
            self._trigger_queued_announcements(self._current)
        self._start_next_queued_announcement()
        self._prepare_next_announcement()

    def _ramp_duck(self, target, duration, callback=None):
        if self._announcement_timeline is not None:
            self._announcement_timeline.stop()
            self._announcement_timeline.deleteLater()
            self._announcement_timeline = None
        start = self._duck_amount
        if duration <= 0 or start == target:
            self._set_duck_amount(target)
            if callback:
                callback()
            return
        timeline = QTimeLine(max(100, int(duration * 1000)), self)
        timeline.setEasingCurve(QEasingCurve.InOutSine)
        timeline.valueChanged.connect(
            lambda value: self._set_duck_amount(start + (target - start) * value)
        )

        def finished():
            self._set_duck_amount(target)
            self._announcement_timeline = None
            timeline.deleteLater()
            if callback:
                callback()

        timeline.finished.connect(finished)
        self._announcement_timeline = timeline
        timeline.start()

    def _cancel_transition(self):
        if self._announcement_timeline is not None:
            self._announcement_timeline.stop()
            self._announcement_timeline.deleteLater()
            self._announcement_timeline = None
        self._prepared_transition = self._transition
        self._transition = None
        self._announcement_active = False
        self._announcement_speaking = False
        self._announcement_items = []
        self._set_duck_amount(0.0)

    def _queued_announcement_items(self):
        items = list(self._announcement_backlog)
        for announcements in (self._pending_announcements, self._ready_announcements):
            for track_items in announcements.values():
                items.extend(track_items)
        if self._prepared_transition:
            items.extend(self._prepared_transition["items"])
        if self._transition and not self._announcement_speaking:
            items.extend(self._transition["items"])
        return items

    def _clear_queued_announcements(self, track_id=None):
        cleared = sum(
            track_id is None or track_id == item["track_id"]
            for item in self._queued_announcement_items()
        )
        if track_id is None:
            self._synthesis_generation += 1
            self._pending_announcements.clear()
            self._ready_announcements.clear()
            self._synthesis_backlog.clear()
            self._announcement_backlog.clear()
        else:
            self._track_synthesis_generations[track_id] = (
                self._track_synthesis_generations.get(track_id, 0) + 1
            )
            self._pending_announcements.pop(track_id, None)
            self._ready_announcements.pop(track_id, None)
            self._synthesis_backlog = [
                item for item in self._synthesis_backlog if item["track_id"] != track_id
            ]
            self._announcement_backlog = [
                item for item in self._announcement_backlog if item["track_id"] != track_id
            ]
        if self._preparing_track_id is not None and track_id in (
            None,
            self._preparing_track_id,
        ):
            self._preparing_track_id = None
        if self._prepared_transition and track_id in (
            None,
            self._prepared_transition["track_id"],
        ):
            self._prepared_transition = None
        if (
            self._transition
            and not self._announcement_speaking
            and track_id in (None, self._transition["track_id"])
        ):
            self._cancel_transition()
            self._prepared_transition = None
        if not self._synthesis_backlog and self._synthesis_process is not None:
            self._close_synthesis_worker()
        if (
            self._deferred_track
            and not self._announcement_speaking
            and track_id in (None, self._deferred_track.id)
        ):
            self._start_deferred_track()
        return cleared

    def _queue_index(self):
        if self._current is None:
            return None
        for i, track in enumerate(self._queue):
            if track is self._current:
                return i
        return next(
            (i for i, track in enumerate(self._queue) if track.path == self._current.path), None
        )

    def play_pause(self, force_play=False):
        if self._current is None:
            if self.model.tracks:
                self.play_track(self.model.tracks[0], queue=self.model.tracks)
            return
        if self.player.current_path is None:
            # After Stop, Play must reload the file, not just unpause.
            self.play_track(self._current)
            return
        if force_play:
            self.player.pause(False)
        else:
            self.player.toggle_pause()

    def next_track(self, automatic=False):
        if self._current is None:
            return
        if automatic and self._repeat == "One":
            self._set_repeat("None")
            self.play_track(self._current, record_history=False)
            return
        if not self._queue:
            return
        if self._playback_future:
            track = self._playback_future.pop()
            self._playback_history.append(self._current)
            self.play_track(track, record_history=False)
            return
        if self._shuffle:
            candidates = [t for t in self._queue if t.path != self._current.path]
            if candidates:
                self.play_track(random.choice(candidates))
            elif self._repeat == "All":
                self.play_track(self._current, record_history=False)
            return
        index = self._queue_index()
        if index is None:
            return
        if index + 1 < len(self._queue):
            self.play_track(self._queue[index + 1])
        elif self._repeat == "All" or not automatic:
            self.play_track(self._queue[0])
        else:
            self.player.stop()
            self.mpris.update_playback_status("Stopped")

    def previous_track(self):
        if self._current is None:
            return
        now = time.monotonic()
        if self.player.current_path and self.player.position > 5 and now >= self._restart_deadline:
            self._seek_to(0)
            self._restart_deadline = now + 5
            return
        if not self._playback_history:
            return
        track = self._playback_history.pop()
        self._playback_future.append(self._current)
        self.play_track(track, record_history=False)

    def _seek_released(self):
        self._seeking = False
        duration = self.player.duration
        if duration > 0:
            self._seek_to(self.seek.value() / 1000 * duration)

    def _seek_to(self, seconds):
        self._restart_deadline = 0
        self.player.seek(seconds)
        self.time_label.setText(format_duration(seconds))
        self.mpris.emit_seeked(int(seconds * 1_000_000))

    def _set_duck_amount(self, amount):
        self._duck_amount = amount
        self._apply_output_volume()

    def _apply_output_volume(self):
        volume = self.volume.value()
        reduction = max(0, volume - self._dj_preferences["duck_volume"])
        self.player.set_volume(volume - self._duck_amount * reduction)

    def _volume_changed(self, value):
        self._apply_output_volume()
        self.mpris.update_volume(value / 100.0)
        self.settings.setValue("volume", value)

    def _shuffle_toggled(self, checked):
        self._shuffle = checked
        self.mpris.update_shuffle(checked)

    def _quick_add_menu(self, track):
        menu = QMenu(self)
        self._populate_playlist_menu(menu, [track.id])
        return menu

    def _show_quick_add_playlist(self):
        track = getattr(self, "_current", None)
        if track is None or not track.id:
            self.quick_add_button.setChecked(False)
            self._show_playlist_feedback("Nothing playing to add.")
            return
        menu = self._quick_add_menu(track)
        self.quick_add_button.setChecked(True)
        menu.exec(self.quick_add_button.mapToGlobal(self.quick_add_button.rect().bottomLeft()))
        self.quick_add_button.setChecked(False)

    def _update_favorite_button(self):
        button = getattr(self, "favorite_button", None)
        if button is None:
            return
        track = getattr(self, "_current", None)
        active = bool(track is not None and track.id and self.library.is_favorite(track.id))
        button.blockSignals(True)
        button.setChecked(active)
        button.blockSignals(False)
        button.setText("")
        button.setEnabled(track is not None and bool(track.id))
        button.setToolTip(
            "Remove current track from Favorites" if active else "Add current track to Favorites"
        )

    def _toggle_favorite(self):
        track = getattr(self, "_current", None)
        if track is None or not track.id:
            self._show_playlist_feedback("Nothing playing to add to Favorites.")
            self._update_favorite_button()
            return
        if self.library.is_favorite(track.id):
            self.library.remove_favorite(track.id)
            self._show_playlist_feedback(f"Removed {track.title} from Favorites.")
        else:
            self.library.add_favorite(track.id)
            self._show_playlist_feedback(f"Added {track.title} to Favorites.")
        self._update_favorite_button()
        if self._view_key == "favorites":
            self.refresh_library()

    def _cycle_repeat(self):
        order = ["None", "All", "One"]
        self._set_repeat(order[(order.index(self._repeat) + 1) % len(order)])

    def _set_repeat(self, repeat):
        self._repeat = repeat
        self.repeat_button.setText(
            {"None": "Repeat", "All": "Repeat All", "One": "Repeat One"}[self._repeat]
        )
        self.repeat_button.setFixedWidth(scaled(76 if self._repeat == "None" else 96, self._zoom))
        self.repeat_button.setChecked(repeat == "All")
        self.repeat_button.setProperty("repeatOnce", repeat == "One")
        self.repeat_button.style().unpolish(self.repeat_button)
        self.repeat_button.style().polish(self.repeat_button)
        self.repeat_button.setToolTip(
            {"None": "Repeat: Off", "All": "Repeat the queue", "One": "Repeat this track once"}[
                repeat
            ]
        )
        if repeat == "One" and not self._announcement_speaking:
            if self._transition:
                self._cancel_transition()
            if self._prepared_transition:
                track_id = self._prepared_transition["track_id"]
                self._ready_announcements.setdefault(track_id, []).extend(
                    self._prepared_transition["items"]
                )
                self._prepared_transition = None
        elif repeat != "One":
            self._prepare_next_announcement()
        self.mpris.update_loop_status(
            {"None": "None", "All": "Playlist", "One": "Track"}[self._repeat]
        )

    def _add_column_actions(self, menu):
        for column, name in enumerate(COLUMNS):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(not self.table.isColumnHidden(column))
            action.toggled.connect(
                lambda checked, c=column: self.table.setColumnHidden(c, not checked)
            )

    def _fit_album_wall(self):
        width = self.albums_grid.maximumViewportSize().width()
        if width <= 0:
            return
        reserve = (
            self.albums_grid.verticalScrollBar().sizeHint().width()
            + 2 * self.albums_grid.frameWidth()
            + 4
        )
        available = width - reserve
        target = scaled(186, self._zoom)
        columns = max(1, available // target)
        size = QSize(available // columns, scaled(216, self._zoom))
        if size != self.albums_grid.gridSize():
            self.albums_grid.setGridSize(size)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonPress and event.button() == Qt.BackButton:
            self.go_back()
            return True
        if event.type() == QEvent.MouseButtonPress and event.button() == Qt.ForwardButton:
            self.go_forward()
            return True
        if event.type() == QEvent.Resize and watched is self.table.viewport():
            self.empty_label.resize(event.size())
        if (
            event.type() == QEvent.Resize
            and watched is self.albums_grid.viewport()
            and event.size().width() != event.oldSize().width()
        ):
            self._album_fit_timer.start()
        return super().eventFilter(watched, event)

    def _header_menu(self, pos):
        menu = QMenu(self)
        self._add_column_actions(menu)
        menu.addSeparator()
        menu.addAction("Restore Default Sort Order", self._reset_track_order)
        menu.exec(self.table.horizontalHeader().viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ dialogs

    def _eq_settings(self):
        return (
            self.settings.value("eq/enabled", True, type=bool),
            float(self.settings.value("eq/preamp", 0.0)),
            [float(g) for g in self.settings.value("eq/gains", [0.0] * 10)],
        )

    def show_equalizer(self):
        if not hasattr(self, "_eq_dialog"):
            self._eq_dialog = EqualizerDialog(self)
            self._eq_dialog.changed.connect(self._eq_changed)
            self._eq_dialog.set_state(*self._eq_settings())
        self._eq_dialog.show()
        self._eq_dialog.raise_()

    def _eq_changed(self, enabled, preamp, gains):
        self.settings.setValue("eq/enabled", enabled)
        self.settings.setValue("eq/preamp", preamp)
        self.settings.setValue("eq/gains", gains)
        if enabled:
            self.player.set_equalizer(preamp, gains)
        else:
            self.player.set_equalizer(0.0, [0.0] * 10)

    def _table_menu(self, pos):
        menu = self._build_table_menu(pos)
        menu.exec(self.table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _group_menu(self, view, pos):
        menu = self._build_group_menu(view, pos)
        if menu.actions():
            menu.exec(view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _build_group_menu(self, view, pos):
        track_ids = [
            track_id for row in context_rows(view, pos) for track_id in row.data(GROUP_TRACK_IDS)
        ]
        menu = QMenu(self)
        if track_ids:
            self._add_playlist_actions(menu, track_ids)
            menu.addSeparator()
            count = len(track_ids)
            noun = "Track" if count == 1 else "Tracks"
            menu.addAction(
                f"Remove {count} {noun} from Library…",
                lambda: self._remove_from_library(track_ids),
            )
        return menu

    def _build_table_menu(self, pos):
        tracks = [self.model.track_at(row.row()) for row in context_rows(self.table, pos)]
        menu = QMenu(self)
        if len(tracks) == 1:
            track = tracks[0]
            menu.addAction("Play", lambda: self.play_track(track, queue=self.model.tracks))
            menu.addAction("Edit Tags…", lambda: self.edit_tags(track))
            menu.addAction(
                "Show in File Manager",
                lambda: self._show_in_file_manager(track),
            )
            menu.addAction("Copy Path", lambda: self._copy_track_path(track))
        if tracks:
            track_ids = list(dict.fromkeys(track.id for track in tracks))
            self._add_playlist_actions(menu, track_ids)
            playlist_id = self._view_playlist
            if playlist_id is not None:
                menu.addAction(
                    "Remove from This Playlist",
                    lambda: self._remove_from_playlist(playlist_id, track_ids),
                )
            menu.addSeparator()
            menu.addAction("Remove from Library…", lambda: self._remove_from_library(track_ids))
            menu.addSeparator()
        columns_menu = menu.addMenu("Columns")
        self._add_column_actions(columns_menu)
        return menu

    def _populate_playlist_menu(self, menu, track_ids):
        for playlist in self.library.playlists(user_only=True):
            menu.addAction(
                playlist["name"],
                lambda checked=False, pid=playlist["id"]: self._add_to_playlist(pid, track_ids),
            )
        menu.addSeparator()
        menu.addAction("New Playlist…", lambda: self._add_to_new_playlist(track_ids))

    def _add_playlist_actions(self, menu, track_ids):
        add_menu = menu.addMenu("Add to Playlist")
        self._populate_playlist_menu(add_menu, track_ids)

    def _show_in_file_manager(self, track):
        from gi.repository import Gio, GLib

        uri = QUrl.fromLocalFile(track.path).toString(QUrl.FullyEncoded)

        def reveal():
            try:
                manager = Gio.DBusProxy.new_for_bus_sync(
                    Gio.BusType.SESSION,
                    Gio.DBusProxyFlags.NONE,
                    None,
                    "org.freedesktop.FileManager1",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1",
                    None,
                )
                manager.call_sync(
                    "ShowItems",
                    GLib.Variant("(ass)", ([uri], "")),
                    Gio.DBusCallFlags.NONE,
                    3000,
                    None,
                )
            except GLib.Error:
                self._bridge.reveal_failed.emit(track.path)

        threading.Thread(target=reveal, daemon=True).start()

    def _open_track_folder(self, path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))
        self._show_status("This file manager could not select the file.", 5000)

    def _copy_track_path(self, track):
        QGuiApplication.clipboard().setText(track.path)
        self._show_status("Track path copied.", 3000)

    def _add_to_playlist(self, playlist_id, track_ids):
        playlist = next(
            (item for item in self.library.playlists(user_only=True) if item["id"] == playlist_id),
            None,
        )
        if playlist is None:
            self._show_playlist_feedback("This playlist is no longer available.")
            return
        try:
            added = self.library.add_to_playlist(playlist_id, track_ids)
        except sqlite3.Error:
            log.exception("Could not add tracks to playlist %s", playlist_id)
            self._show_playlist_feedback(
                f"Could not add the selected tracks to {playlist['name']}."
            )
            return
        self.refresh_playlists()
        duplicate = len(track_ids) - added
        name = playlist["name"]
        if added == 1 and len(track_ids) == 1:
            track = self.library.get(track_ids[0])
            label = track.title if track is not None else "track"
            message = f"Added {label} to {name}."
        elif added:
            message = f"Added {added} to {name}."
        else:
            message = f"Already in {name}."
        if added and duplicate:
            message += f" {duplicate} already in the playlist."
        self._show_playlist_feedback(message)

    def _show_status(self, message, timeout=0):
        label = getattr(self, "playlist_feedback", None)
        if label is None:
            return
        label.setTextFormat(Qt.PlainText)
        label.setText(message)
        label.setProperty("active", bool(timeout))
        label.style().unpolish(label)
        label.style().polish(label)
        label.show()
        timer = getattr(self, "_feedback_timer", None)
        if timer is not None:
            if timeout:
                timer.start(timeout)
            else:
                timer.stop()

    def _show_playlist_feedback(self, message):
        self._show_status(message, 4500)

    def _clear_playlist_feedback(self):
        label = self.playlist_feedback
        label.clear()
        label.setProperty("active", False)
        label.style().unpolish(label)
        label.style().polish(label)

    def _add_to_new_playlist(self, track_ids):
        playlist_id = self.new_playlist()
        if playlist_id is not None:
            self._add_to_playlist(playlist_id, track_ids)

    def _remove_from_playlist(self, playlist_id, track_ids):
        self.library.remove_from_playlist(playlist_id, track_ids)
        self.refresh_playlists()
        self.refresh_library()

    def _remove_from_library(self, track_ids):
        prevent_reimport = self._confirm_track_removal(track_ids)
        if prevent_reimport is None:
            return
        self.library.remove_tracks(track_ids, prevent_reimport=prevent_reimport)
        if self._current is not None and self._current.id in track_ids:
            self._play_started = None
        self.refresh_playlists()
        self.refresh_library()
        count = len(track_ids)
        noun = "track" if count == 1 else "tracks"
        self._show_status(f"Removed {count} {noun} from the library. Audio files were kept.", 5000)

    def _confirm_track_removal(self, track_ids):
        """Return the exclusion choice, or None when the user cancels."""
        if not self.settings.value("library/confirm_remove", True, type=bool):
            return self.settings.value("library/prevent_reimport", False, type=bool)

        dialog = QDialog(self)
        dialog.setWindowTitle("Remove from Library")
        layout = QVBoxLayout(dialog)
        count = len(track_ids)
        track = self.library.get(track_ids[0]) if count == 1 else None
        name = (track.title or Path(track.path).stem) if track else f"{count} tracks"
        label = QLabel(f"Remove {name} from the library?")
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)

        target = "this track" if count == 1 else "these tracks"
        prevent = QCheckBox(f"Prevent importing {target} again during rescans.")
        prevent.setChecked(self.settings.value("library/prevent_reimport", False, type=bool))
        layout.addWidget(prevent)
        dont_ask = QCheckBox("Don't ask me again.")
        layout.addWidget(dont_ask)

        buttons = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No)
        buttons.button(QDialogButtonBox.No).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        accepted = dialog.exec() == QDialog.Accepted
        exclude = prevent.isChecked()
        skip_confirmation = dont_ask.isChecked()
        dialog.deleteLater()
        if not accepted:
            return None

        self.settings.setValue("library/prevent_reimport", exclude)
        if skip_confirmation:
            self.settings.setValue("library/confirm_remove", False)
        return exclude

    def edit_tags(self, track):
        dialog = TagEditorDialog(track, self)
        if not dialog.exec():
            return
        tags = dialog.tags()
        try:
            write_tags(track.path, tags)
        except Exception as exc:
            QMessageBox.critical(
                self,
                APP_NAME,
                f"Could not save tags. The original file was left untouched.\n\n{exc}",
            )
            return
        self.library.update_tags(track.id, tags)
        self.refresh_library()
        self._show_status(f"Tags saved: {Path(track.path).name}", 5000)

    # ------------------------------------------------------------------ settings & lifecycle

    def _restore_settings(self):
        self._apply_zoom(display_zoom(self.settings))
        self.volume.setValue(int(self.settings.value("volume", 80)))
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self._eq_changed(*self._eq_settings())

    def toggle_visible(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def closeEvent(self, event):
        if not self._really_quit and self.tray.isVisible():
            self.hide()
            self.tray.showMessage(
                APP_NAME,
                "Refrain is still running. Use the tray icon to restore or quit.",
                QSystemTrayIcon.Information,
                3000,
            )
            event.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(event)

    def quit_app(self):
        self._really_quit = True
        self._record_play()
        self.scrobbler.close()
        self.settings.setValue("geometry", self.saveGeometry())
        self.tray.hide()
        self.player.close()
        self.mpris.stop()
        self.library.close()
        self.app.quit()
