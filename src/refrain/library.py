"""SQLite-backed music library.

The database stores metadata and absolute paths only — audio files are never
copied, moved or modified by the scanner.
"""

import logging
import os
import sqlite3
import threading
from pathlib import Path

from .tags import SUPPORTED_EXTENSIONS, read_tags

log = logging.getLogger(__name__)

DEFAULT_DB_PATH = (
    Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    / "refrain"
    / "library.db"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    album TEXT NOT NULL DEFAULT '',
    album_artist TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    track TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks(artist);
CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album);

CREATE TABLE IF NOT EXISTS sources (
    path TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS excluded_paths (
    path TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    owned_by_mcp INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    PRIMARY KEY (playlist_id, track_id)
);

CREATE TABLE IF NOT EXISTS favorites (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    added_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    played_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plays_track ON plays(track_id);
CREATE INDEX IF NOT EXISTS idx_plays_time ON plays(played_at);
"""


class Track:
    COLUMNS = (
        "id",
        "path",
        "title",
        "artist",
        "album",
        "album_artist",
        "genre",
        "year",
        "track",
        "duration",
    )

    def __init__(
        self,
        id,
        path,
        title="",
        artist="",
        album="",
        album_artist="",
        genre="",
        year="",
        track="",
        duration=0.0,
    ):
        self.id = id
        self.path = path
        self.title = title
        self.artist = artist
        self.album = album
        self.album_artist = album_artist
        self.genre = genre
        self.year = year
        self.track = track
        self.duration = duration

    @classmethod
    def from_row(cls, row):
        return cls(**{key: row[key] for key in cls.COLUMNS})


def iter_audio_files(roots):
    """Yield supported audio files under *roots*, sorted, following nothing exotic."""
    for root in roots:
        root = Path(root)
        if root.is_file() and root.suffix.lower() in SUPPORTED_EXTENSIONS:
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if p.suffix.lower() in SUPPORTED_EXTENSIONS:
                    yield p


def _is_image_file(path):
    """Detect images even when they have been given an audio extension."""
    try:
        with open(path, "rb") as file:
            header = file.read(12)
    except OSError:
        return False
    return header.startswith(
        (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM")
    ) or (len(header) == 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP")


_DUPLICATE_DURATION_TOLERANCE = 2.0


def _audio_quality(candidate):
    tags = candidate["tags"]
    bitrate = tags.bitrate
    if not bitrate and tags.duration:
        bitrate = round(candidate["stat"].st_size * 8 / tags.duration)
    return bitrate, tags.sample_rate, tags.bits_per_sample


def _best_quality(candidates):
    best = min(candidates, key=lambda candidate: candidate["order"])
    for candidate in candidates:
        if _audio_quality(candidate) > _audio_quality(best):
            best = candidate
    return best


def _select_unique(candidates):
    groups = {}
    for candidate in candidates:
        tags = candidate["tags"]
        groups.setdefault((tags.title, tags.artist, tags.album), []).append(candidate)

    selected = []
    duplicates = 0
    for group in groups.values():
        matches = []
        for candidate in sorted(group, key=lambda candidate: candidate["tags"].duration):
            # Encoders and containers can report slightly different durations.
            # Anchor to the shortest match so tolerance cannot chain across versions.
            if (
                matches
                and candidate["tags"].duration - matches[0]["tags"].duration
                > _DUPLICATE_DURATION_TOLERANCE
            ):
                selected.append(_best_quality(matches))
                duplicates += len(matches) - 1
                matches = []
            matches.append(candidate)
        if matches:
            selected.append(_best_quality(matches))
            duplicates += len(matches) - 1

    selected.sort(key=lambda candidate: candidate["order"])
    return selected, duplicates


class Library:
    """Thread-safe wrapper around the SQLite database."""

    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)
            self._conn.execute("BEGIN IMMEDIATE")
            columns = self._conn.execute("PRAGMA table_info(playlists)").fetchall()
            if not any(column["name"] == "owned_by_mcp" for column in columns):
                self._conn.execute(
                    "ALTER TABLE playlists ADD COLUMN owned_by_mcp INTEGER NOT NULL DEFAULT 0"
                )

    def close(self):
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ sources

    def add_source(self, path):
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO sources(path) VALUES (?)", (str(Path(path).resolve()),)
            )

    def sources(self):
        with self._lock:
            rows = self._conn.execute("SELECT path FROM sources ORDER BY path").fetchall()
        return [r["path"] for r in rows]

    # ------------------------------------------------------------------ scanning

    def scan(
        self,
        roots,
        progress=None,
    ):
        """Scan *roots*, adding new files and re-reading changed ones.

        Returns ``(added, updated)``.  Files are opened read-only; nothing is
        written outside the database.  Existing rows for files that vanished
        from disk are pruned.
        """
        roots = list(roots)
        for root in roots:
            self.add_source(root)
        added = updated = 0
        files = list(iter_audio_files(roots))
        with self._lock:
            known = {
                row["path"]: (row["mtime"], row["size"])
                for row in self._conn.execute("SELECT path, mtime, size FROM tracks")
            }
            excluded = {
                row["path"] for row in self._conn.execute("SELECT path FROM excluded_paths")
            }
        seen = set()
        candidates = []
        skipped = 0
        if progress:
            progress(0, len(files), None)
        for index, path in enumerate(files):
            resolved = str(path.resolve())
            if progress:
                progress(index + 1, len(files), path)
            if resolved in excluded or _is_image_file(path):
                continue
            try:
                stat = path.stat()
                tags = read_tags(path)
            except Exception:
                skipped += 1
                continue
            candidates.append({"resolved": resolved, "tags": tags, "stat": stat, "order": index})

        selected, duplicates = _select_unique(candidates)
        for candidate in selected:
            resolved = candidate["resolved"]
            tags = candidate["tags"]
            stat = candidate["stat"]
            seen.add(resolved)
            previous = known.get(resolved)
            if previous and previous[0] == stat.st_mtime and previous[1] == stat.st_size:
                continue
            self._upsert(resolved, tags, stat.st_mtime, stat.st_size)
            if previous:
                updated += 1
            else:
                added += 1
        self._prune_missing(seen, roots)
        if skipped:
            log.info("Skipped %d unreadable audio files", skipped)
        if duplicates:
            log.info("Skipped %d duplicate audio files", duplicates)
        return added, updated

    def _upsert(self, path, tags, mtime, size):
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO tracks(path, title, artist, album, album_artist, genre, year,
                                   track, duration, mtime, size)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    title=excluded.title, artist=excluded.artist, album=excluded.album,
                    album_artist=excluded.album_artist, genre=excluded.genre,
                    year=excluded.year, track=excluded.track, duration=excluded.duration,
                    mtime=excluded.mtime, size=excluded.size
                """,
                (
                    path,
                    tags.title,
                    tags.artist,
                    tags.album,
                    tags.album_artist,
                    tags.genre,
                    tags.year,
                    tags.track,
                    tags.duration,
                    mtime,
                    size,
                ),
            )

    def _prune_missing(self, seen, roots):
        root_paths = [Path(r).resolve() for r in roots]

        def under_roots(path):
            p = Path(path)
            return any(p == root or root in p.parents for root in root_paths)

        with self._lock, self._conn:
            rows = self._conn.execute("SELECT id, path FROM tracks").fetchall()
            stale = [
                r["id"]
                for r in rows
                if under_roots(r["path"])
                and (r["path"] not in seen or not Path(r["path"]).exists())
            ]
            self._conn.executemany("DELETE FROM tracks WHERE id = ?", [(i,) for i in stale])

    # ------------------------------------------------------------------ queries

    def tracks(self, search=""):
        sql = "SELECT * FROM tracks"
        params = ()
        if search:
            like = f"%{search}%"
            sql += " WHERE title LIKE ? OR artist LIKE ? OR album LIKE ? OR genre LIKE ?"
            params = (like, like, like, like)
        sql += " ORDER BY artist COLLATE NOCASE, album COLLATE NOCASE, track, title COLLATE NOCASE"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [Track.from_row(r) for r in rows]

    def get(self, track_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if row is None:
            return None
        return Track.from_row(row)

    def update_tags(self, track_id, tags):
        """Update the cached metadata after a successful on-disk tag write."""
        stat = None
        with self._lock:
            row = self._conn.execute("SELECT path FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if row:
            stat = os.stat(row["path"])
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE tracks SET title=?, artist=?, album=?, album_artist=?, genre=?,
                                  year=?, track=?, mtime=?, size=?
                WHERE id = ?
                """,
                (
                    tags.title,
                    tags.artist,
                    tags.album,
                    tags.album_artist,
                    tags.genre,
                    tags.year,
                    tags.track,
                    stat.st_mtime if stat else 0,
                    stat.st_size if stat else 0,
                    track_id,
                ),
            )

    def remove_tracks(self, track_ids, prevent_reimport=False):
        """Remove database entries and related rows, never the audio files."""
        track_ids = list(track_ids)
        if not track_ids:
            return
        with self._lock, self._conn:
            if prevent_reimport:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO excluded_paths(path) SELECT path FROM tracks WHERE id = ?",
                    ((track_id,) for track_id in track_ids),
                )
            self._conn.executemany("DELETE FROM tracks WHERE id = ?", ((i,) for i in track_ids))

    def excluded_paths(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT path FROM excluded_paths ORDER BY path COLLATE NOCASE"
            ).fetchall()
        return [row["path"] for row in rows]

    def allow_reimport(self, paths):
        with self._lock, self._conn:
            self._conn.executemany(
                "DELETE FROM excluded_paths WHERE path = ?", [(path,) for path in paths]
            )

    # ------------------------------------------------------------------ playlists

    def create_playlist(self, name, track_ids=(), *, owned_by_mcp=False):
        name = name.strip()
        if not name:
            raise ValueError("Playlist name cannot be empty")
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if owned_by_mcp:
                self._validate_playlist_tracks(track_ids)
            cursor = self._conn.execute(
                "INSERT INTO playlists(name, owned_by_mcp) VALUES (?, ?)", (name, owned_by_mcp)
            )
            playlist_id = cursor.lastrowid
            added = self._append_playlist_tracks(playlist_id, track_ids)
            return (playlist_id, added) if owned_by_mcp else playlist_id

    def rename_playlist(self, playlist_id, name):
        with self._lock, self._conn:
            self._conn.execute("UPDATE playlists SET name = ? WHERE id = ?", (name, playlist_id))

    def _require_mcp_playlist(self, playlist_id):
        row = self._conn.execute(
            "SELECT owned_by_mcp FROM playlists WHERE id = ?", (playlist_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown playlist ID: {playlist_id}")
        if not row["owned_by_mcp"]:
            raise ValueError(f"Playlist {playlist_id} is not owned by MCP")

    def delete_playlist(self, playlist_id, *, require_mcp_owner=False):
        with self._lock, self._conn:
            if require_mcp_owner:
                self._conn.execute("BEGIN IMMEDIATE")
                self._require_mcp_playlist(playlist_id)
            cursor = self._conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
            return bool(cursor.rowcount)

    def playlists(self, *, include_ownership=False, user_only=False):
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT p.id, p.name, p.owned_by_mcp, COUNT(i.track_id) AS count
                FROM playlists p LEFT JOIN playlist_items i ON i.playlist_id = p.id
                WHERE NOT ? OR p.owned_by_mcp = 0
                GROUP BY p.id ORDER BY p.name COLLATE NOCASE
                """,
                (user_only,),
            ).fetchall()
        playlists = [{"id": row["id"], "name": row["name"], "count": row["count"]} for row in rows]
        if include_ownership:
            for playlist, row in zip(playlists, rows):
                playlist["owned_by_mcp"] = bool(row["owned_by_mcp"])
        return playlists

    def _validate_playlist_tracks(self, track_ids):
        missing = [track_id for track_id in dict.fromkeys(track_ids) if self.get(track_id) is None]
        if missing:
            raise ValueError(f"Unknown track IDs: {missing}")

    def _append_playlist_tracks(self, playlist_id, track_ids):
        position = self._conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()[0]
        cursor = self._conn.executemany(
            "INSERT OR IGNORE INTO playlist_items(playlist_id, position, track_id) VALUES (?, ?, ?)",
            [
                (playlist_id, position + offset, track_id)
                for offset, track_id in enumerate(track_ids)
            ],
        )
        return cursor.rowcount

    def add_to_playlist(self, playlist_id, track_ids, *, require_mcp_owner=False):
        with self._lock, self._conn:
            if require_mcp_owner:
                self._conn.execute("BEGIN IMMEDIATE")
                self._require_mcp_playlist(playlist_id)
                self._validate_playlist_tracks(track_ids)
            return self._append_playlist_tracks(playlist_id, track_ids)

    def remove_from_playlist(self, playlist_id, track_ids, *, require_mcp_owner=False):
        with self._lock, self._conn:
            if require_mcp_owner:
                self._conn.execute("BEGIN IMMEDIATE")
                self._require_mcp_playlist(playlist_id)
                self._validate_playlist_tracks(track_ids)
            cursor = self._conn.executemany(
                "DELETE FROM playlist_items WHERE playlist_id = ? AND track_id = ?",
                [(playlist_id, track_id) for track_id in track_ids],
            )
            return cursor.rowcount

    # ------------------------------------------------------------------ favorites

    def add_favorite(self, track_id):
        import time

        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO favorites(track_id, added_at) VALUES (?, ?)",
                (track_id, int(time.time())),
            )
            return bool(cursor.rowcount)

    def remove_favorite(self, track_id):
        with self._lock, self._conn:
            cursor = self._conn.execute("DELETE FROM favorites WHERE track_id = ?", (track_id,))
            return bool(cursor.rowcount)

    def is_favorite(self, track_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM favorites WHERE track_id = ?", (track_id,)
            ).fetchone()
        return row is not None

    def favorite_tracks(self):
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT t.* FROM favorites f
                JOIN tracks t ON t.id = f.track_id
                ORDER BY f.added_at DESC, t.title COLLATE NOCASE, t.id
                """
            ).fetchall()
        return [Track.from_row(row) for row in rows]

    # ------------------------------------------------------------------ play history

    def record_play(self, track_id, played_at=None, *, path=None):
        """Record a qualified listen if the track is still in the library."""
        import time

        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO plays(track_id, played_at)
                SELECT id, ? FROM tracks WHERE id = ? AND (? IS NULL OR path = ?)
                """,
                (int(played_at or time.time()), track_id, path, path),
            )
            return bool(cursor.rowcount)

    def play_counts(self):
        """Map track_id -> (play_count, last_played_at)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT track_id, COUNT(*) AS count, MAX(played_at) AS last FROM plays GROUP BY track_id"
            ).fetchall()
        return {r["track_id"]: (r["count"], r["last"]) for r in rows}

    def top_tracks(self, limit=25, *, first_to_count=False):
        """Most-played tracks, most plays first."""
        tie_break = "MAX(p.id), t.id" if first_to_count else "last_played DESC, t.id"
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT t.*, COUNT(p.id) AS play_count, MAX(p.played_at) AS last_played
                FROM plays p JOIN tracks t ON t.id = p.track_id
                GROUP BY p.track_id ORDER BY play_count DESC, {tie_break} LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "track": Track.from_row(r),
                "play_count": r["play_count"],
                "last_played": r["last_played"],
            }
            for r in rows
        ]

    def least_played_tracks(self, limit=100):
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT t.* FROM tracks t LEFT JOIN plays p ON t.id = p.track_id
                GROUP BY t.id
                ORDER BY COUNT(p.id), t.title COLLATE NOCASE, t.artist COLLATE NOCASE, t.id
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [Track.from_row(row) for row in rows]

    def recent_plays(self, limit=50):
        """Most recent qualified listens, newest first."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT t.*, p.played_at FROM plays p
                JOIN tracks t ON t.id = p.track_id
                ORDER BY p.played_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [{"track": Track.from_row(r), "played_at": r["played_at"]} for r in rows]

    def playlist_tracks(self, playlist_id):
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT t.* FROM playlist_items i
                JOIN tracks t ON t.id = i.track_id
                WHERE i.playlist_id = ? ORDER BY i.position
                """,
                (playlist_id,),
            ).fetchall()
        return [Track.from_row(r) for r in rows]
