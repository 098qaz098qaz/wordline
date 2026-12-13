from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from bisect import bisect_right
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from shadowing_player.transcription.postprocessor import TranscriptSegment, TranscriptWord
from shadowing_player.transcription.service import TranscriptionCancelled


CACHE_VERSION = "small-multilingual-words-3"
TRANSLATION_VERSION = f"{CACHE_VERSION}:reading-2:argos-en-zh-1.9"


def media_fingerprint(path: Path, cancelled=lambda: False) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(4 * 1024 * 1024), b""):
            if cancelled():
                raise TranscriptionCancelled()
            digest.update(block)
    return digest.hexdigest()


def encode_segments(segments: list[TranscriptSegment]) -> str:
    return json.dumps([asdict(segment) for segment in segments], ensure_ascii=False)


def decode_segments(data: str) -> list[TranscriptSegment]:
    return [
        TranscriptSegment(
            start_ms=segment["start_ms"],
            end_ms=segment["end_ms"],
            text=segment["text"],
            words=tuple(TranscriptWord(**word) for word in segment["words"]),
        )
        for segment in json.loads(data)
    ]


class Timeline:
    def __init__(self, segments: list[TranscriptSegment]) -> None:
        self.segments = segments
        self.segment_starts = [segment.start_ms for segment in segments]
        self.words = sorted(
            (word.start_ms, row, column, word.end_ms)
            for row, segment in enumerate(segments)
            for column, word in enumerate(segment.words)
        )
        self.word_starts = [item[0] for item in self.words]

    def locate(self, position_ms: int) -> tuple[int, int]:
        index = bisect_right(self.word_starts, position_ms) - 1
        if index >= 0:
            _, row, column, end_ms = self.words[index]
            if position_ms < end_ms:
                return row, column
        return bisect_right(self.segment_starts, position_ms) - 1, -1


@dataclass(frozen=True)
class VocabularyEntry:
    word: str
    context: str
    media_path: str
    media_title: str
    position_ms: int
    demo: bool = False


@dataclass(frozen=True)
class Bookmark:
    position_ms: int
    title: str
    category: str = ""


@dataclass(frozen=True)
class Playlist:
    id: int
    name: str
    category: str


def vocabulary_word(text: str) -> str:
    return re.sub(r"^[\W_]+|[\W_]+$", "", text.replace("’", "'")).casefold()


class StudyLibrary:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as database:
            database.executescript("""
                CREATE TABLE IF NOT EXISTS transcripts (
                    fingerprint TEXT NOT NULL,
                    version TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (fingerprint, version)
                );
                CREATE TABLE IF NOT EXISTS vocabulary (
                    id INTEGER PRIMARY KEY,
                    word TEXT NOT NULL UNIQUE,
                    context TEXT NOT NULL,
                    media_path TEXT NOT NULL,
                    media_title TEXT NOT NULL,
                    position_ms INTEGER NOT NULL,
                    demo INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS translations (
                    fingerprint TEXT NOT NULL,
                    version TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (fingerprint, version)
                );
                CREATE TABLE IF NOT EXISTS bookmarks (
                    fingerprint TEXT NOT NULL,
                    position_ms INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    PRIMARY KEY (fingerprint, position_ms)
                );
                CREATE TABLE IF NOT EXISTS playlist (
                    path TEXT PRIMARY KEY COLLATE NOCASE,
                    sort_order INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS media_lists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL COLLATE NOCASE,
                    category TEXT NOT NULL COLLATE NOCASE,
                    UNIQUE (name, category)
                );
                CREATE TABLE IF NOT EXISTS media_list_items (
                    list_id INTEGER NOT NULL REFERENCES media_lists(id) ON DELETE CASCADE,
                    path TEXT NOT NULL COLLATE NOCASE,
                    sort_order INTEGER NOT NULL,
                    PRIMARY KEY (list_id, path)
                );
                CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            database.execute("BEGIN IMMEDIATE")
            if "category" not in {row[1] for row in database.execute("PRAGMA table_info(bookmarks)")}:
                database.execute("ALTER TABLE bookmarks ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            if not database.execute("SELECT 1 FROM preferences WHERE name = 'playlist_migrated'").fetchone():
                default_id = database.execute(
                    "INSERT INTO media_lists(name, category) VALUES ('默认列表', '')"
                ).lastrowid
                database.execute(
                    "INSERT INTO media_list_items SELECT ?, path, sort_order FROM playlist", (default_id,)
                )
                database.execute("INSERT INTO preferences VALUES ('playlist_migrated', '1')")

    @contextmanager
    def connection(self):
        database = sqlite3.connect(self.path, timeout=5)
        database.execute("PRAGMA foreign_keys = ON")
        try:
            with database:
                yield database
        finally:
            database.close()

    def cached(self, fingerprint: str) -> list[TranscriptSegment] | None:
        with self.connection() as database:
            row = database.execute(
                "SELECT payload FROM transcripts WHERE fingerprint = ? AND version = ?",
                (fingerprint, CACHE_VERSION),
            ).fetchone()
        if row is not None:
            try:
                return decode_segments(row[0])
            except (ValueError, TypeError, KeyError):
                return None
        return None

    def save_transcript(self, fingerprint: str, segments: list[TranscriptSegment]) -> None:
        with self.connection() as database:
            database.execute(
                "INSERT OR REPLACE INTO transcripts VALUES (?, ?, ?)",
                (fingerprint, CACHE_VERSION, encode_segments(segments)),
            )

    def cached_translation(self, fingerprint: str, count: int) -> list[str] | None:
        with self.connection() as database:
            row = database.execute(
                "SELECT payload FROM translations WHERE fingerprint = ? AND version = ?",
                (fingerprint, TRANSLATION_VERSION),
            ).fetchone()
        if row is None:
            return None
        try:
            values = json.loads(row[0])
        except ValueError:
            return None
        if isinstance(values, list) and len(values) == count and all(isinstance(s, str) for s in values):
            return values
        return None

    def save_translation(self, fingerprint: str, values: list[str]) -> None:
        with self.connection() as database:
            database.execute(
                "INSERT OR REPLACE INTO translations VALUES (?, ?, ?)",
                (fingerprint, TRANSLATION_VERSION, json.dumps(values, ensure_ascii=False)),
            )

    def bookmarks(self, fingerprint: str) -> list[Bookmark]:
        with self.connection() as database:
            rows = database.execute(
                "SELECT position_ms, title, category FROM bookmarks WHERE fingerprint = ? ORDER BY position_ms",
                (fingerprint,),
            ).fetchall()
        return [Bookmark(*row) for row in rows]

    def toggle_bookmark(self, fingerprint: str, bookmark: Bookmark) -> bool:
        with self.connection() as database:
            removed = database.execute(
                "DELETE FROM bookmarks WHERE fingerprint = ? AND position_ms = ?",
                (fingerprint, bookmark.position_ms),
            ).rowcount
            if removed:
                return False
            database.execute(
                "INSERT INTO bookmarks (fingerprint, position_ms, title, category) VALUES (?, ?, ?, ?)",
                (fingerprint, bookmark.position_ms, bookmark.title, bookmark.category),
            )
        return True

    def rename_bookmark(self, fingerprint: str, position_ms: int, title: str) -> None:
        with self.connection() as database:
            database.execute(
                "UPDATE bookmarks SET title = ? WHERE fingerprint = ? AND position_ms = ?",
                (title.strip(), fingerprint, position_ms),
            )

    def edit_bookmark(self, fingerprint: str, bookmark: Bookmark) -> None:
        with self.connection() as database:
            database.execute(
                "UPDATE bookmarks SET title = ?, category = ? WHERE fingerprint = ? AND position_ms = ?",
                (bookmark.title, bookmark.category, fingerprint, bookmark.position_ms),
            )

    def playlists(self) -> list[Playlist]:
        with self.connection() as database:
            return [
                Playlist(*row) for row in database.execute(
                    "SELECT id, name, category FROM media_lists ORDER BY category, name, id"
                )
            ]

    def save_playlist(self, name: str, category: str, playlist_id: int | None = None) -> int:
        with self.connection() as database:
            if playlist_id is None:
                return database.execute(
                    "INSERT INTO media_lists(name, category) VALUES (?, ?)",
                    (name.strip(), category.strip()),
                ).lastrowid
            database.execute(
                "UPDATE media_lists SET name = ?, category = ? WHERE id = ?",
                (name.strip(), category.strip(), playlist_id),
            )
            return playlist_id

    def delete_playlist(self, playlist_id: int) -> None:
        with self.connection() as database:
            database.execute("BEGIN IMMEDIATE")
            database.execute("DELETE FROM media_lists WHERE id = ?", (playlist_id,))
            if not database.execute("SELECT 1 FROM media_lists LIMIT 1").fetchone():
                database.execute("INSERT INTO media_lists(name, category) VALUES ('默认列表', '')")

    def playlist(self, playlist_id: int) -> list[Path]:
        with self.connection() as database:
            rows = database.execute(
                "SELECT path FROM media_list_items WHERE list_id = ? ORDER BY sort_order",
                (playlist_id,),
            ).fetchall()
        return [Path(row[0]) for row in rows]

    def add_to_playlist(self, playlist_id: int, paths: list[Path]) -> None:
        with self.connection() as database:
            database.execute("BEGIN IMMEDIATE")
            start = database.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM media_list_items WHERE list_id = ?",
                (playlist_id,),
            ).fetchone()[0]
            database.executemany(
                "INSERT OR IGNORE INTO media_list_items VALUES (?, ?, ?)",
                ((playlist_id, str(path), start + index) for index, path in enumerate(paths)),
            )

    def remove_from_playlist(self, playlist_id: int, path: Path) -> None:
        with self.connection() as database:
            database.execute("DELETE FROM media_list_items WHERE list_id = ? AND path = ?",
                             (playlist_id, str(path)))

    def reorder_playlist(self, playlist_id: int, paths: list[Path]) -> None:
        with self.connection() as database:
            database.execute("BEGIN IMMEDIATE")
            current = database.execute(
                "SELECT path FROM media_list_items WHERE list_id = ?", (playlist_id,)
            ).fetchall()
            if len(paths) != len(current) or set(paths) != {Path(row[0]) for row in current}:
                raise ValueError("列表内容已变更，请重试。")
            database.executemany(
                "UPDATE media_list_items SET sort_order = ? WHERE list_id = ? AND path = ?",
                ((index, playlist_id, str(path)) for index, path in enumerate(paths)),
            )

    def preference(self, name: str, default: str) -> str:
        with self.connection() as database:
            row = database.execute("SELECT value FROM preferences WHERE name = ?", (name,)).fetchone()
        return row[0] if row is not None else default

    def set_preference(self, name: str, value: str) -> None:
        with self.connection() as database:
            database.execute("INSERT OR REPLACE INTO preferences VALUES (?, ?)", (name, value))

    def save_word(self, entry: VocabularyEntry) -> bool:
        with self.connection() as database:
            cursor = database.execute(
                """
                INSERT OR IGNORE INTO vocabulary
                (word, context, media_path, media_title, position_ms, demo)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (entry.word, entry.context, entry.media_path, entry.media_title,
                 entry.position_ms, entry.demo),
            )
            return cursor.rowcount == 1

    def vocabulary(self) -> list[VocabularyEntry]:
        with self.connection() as database:
            rows = database.execute(
                """SELECT word, context, media_path, media_title, position_ms, demo
                   FROM vocabulary ORDER BY id DESC"""
            ).fetchall()
        return [VocabularyEntry(*row) for row in rows]

    def remove_word(self, word: str) -> None:
        with self.connection() as database:
            database.execute("DELETE FROM vocabulary WHERE word = ?", (word,))
