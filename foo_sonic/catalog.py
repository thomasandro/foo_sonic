"""Incremental catalogue and exact cosine search in bounded batches."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from collections.abc import Iterable, Iterator
from itertools import batched
import os
from pathlib import Path
import sqlite3
import sys
from time import monotonic

import numpy as np

from .audio import DIMENSIONS, PIPELINE_ID, Embedder, SilentTrack, TrackError


AUDIO_EXTENSIONS = {
    ".aac", ".aif", ".aiff", ".alac", ".ape", ".dsf", ".dff", ".flac", ".m4a",
    ".m4b", ".mp2", ".mp3", ".mp4", ".mpc", ".ogg", ".oga", ".opus", ".tak",
    ".tta", ".wav", ".wma", ".wv",
}
VECTOR_BYTES = DIMENSIONS * np.dtype("<f4").itemsize
SEARCH_BATCH_SIZE = 4096


@dataclass(frozen=True)
class Track:
    path: Path
    key: str
    mtime_ns: int
    size: int

    @classmethod
    def read(cls, path: Path):
        stat = path.stat()
        return cls(path, path_key(path), stat.st_mtime_ns, stat.st_size)


@dataclass(frozen=True)
class Neighbor:
    path: str
    score: float


def path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def write_playlist(destination: Path, paths: Iterable[str]) -> None:
    paths = list(paths)
    if any("\n" in path or "\r" in path for path in paths):
        raise ValueError("A result contains a line break and cannot be exported to M3U8.")
    with destination.open("x", encoding="utf-8-sig", newline="\r\n") as playlist:
        playlist.write("#EXTM3U\n")
        playlist.writelines(f"{path}\n" for path in paths)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def walk_audio(roots: list[Path], on_error):
    for root in roots:
        if root.is_file():
            if root.suffix.lower() not in AUDIO_EXTENSIONS:
                raise ValueError(f"Unsupported audio extension: {root}")
            yield root
            continue
        for folder, directories, files in os.walk(root, onerror=on_error):
            parent = Path(folder)
            directories[:] = [
                name for name in directories if not (parent / name).is_junction()
            ]
            for name in files:
                path = parent / name
                if path.suffix.lower() in AUDIO_EXTENSIONS:
                    yield path


@contextmanager
def open_catalog(path: Path, write: bool = False, *, create: bool = True):
    if write and create:
        path.parent.mkdir(parents=True, exist_ok=True)
    mode = "ro"
    if write:
        mode = "rwc" if create else "rw"
    conn = sqlite3.connect(
        path.absolute().as_uri() + f"?mode={mode}",
        uri=True, timeout=30,
    )
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and write and create and not conn.execute("SELECT 1 FROM sqlite_schema").fetchone():
            conn.execute("CREATE TABLE pipeline (id TEXT NOT NULL)")
            conn.execute("INSERT INTO pipeline VALUES (?)", (PIPELINE_ID,))
            conn.execute(f"""
                CREATE TABLE tracks (
                    id INTEGER PRIMARY KEY,
                    path_key TEXT NOT NULL UNIQUE,
                    path TEXT NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    size INTEGER NOT NULL,
                    embedding BLOB CHECK (length(embedding) = {VECTOR_BYTES}),
                    error TEXT,
                    CHECK ((embedding IS NULL) <> (error IS NULL))
                )
            """)
            conn.execute("PRAGMA user_version = 1")
            version = 1
        if version != 1 or conn.execute("SELECT id FROM pipeline").fetchall() != [(PIPELINE_ID,)]:
            raise ValueError("Incompatible catalogue. Use a separate database for this pipeline.")
        if write:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS silent_tracks (
                    path_key TEXT PRIMARY KEY, path TEXT NOT NULL, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL
                ) WITHOUT ROWID
            """)
            conn.commit()
            conn.execute("PRAGMA journal_mode = WAL")
        yield conn
    finally:
        conn.close()


def lookup(conn: sqlite3.Connection, key: str):
    return conn.execute(
        "SELECT mtime_ns, size, embedding, error FROM tracks WHERE path_key = ?", (key,)
    ).fetchone()


def analyze(embedder: Embedder, track: Track):
    try:
        vector = embedder.embed(track.path).astype("<f4", copy=False).tobytes()
    except SilentTrack as exc:
        return track, None, exc
    except (TrackError, OSError) as exc:
        return track, None, str(exc)
    return track, vector, None


def catalogue_counts(conn: sqlite3.Connection) -> tuple[int, int, int]:
    if has_silence_table(conn):
        return conn.execute("""
            SELECT count(embedding), count(error), (SELECT count(*) FROM silent_tracks) FROM tracks
        """).fetchone()
    return conn.execute("SELECT count(embedding), count(error), 0 FROM tracks").fetchone()


def has_silence_table(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'silent_tracks'"
    ).fetchone() is not None


def cached_silence(conn: sqlite3.Connection, track: Track) -> bool:
    return conn.execute(
        "SELECT 1 FROM silent_tracks WHERE path_key = ? AND mtime_ns = ? AND size = ?",
        (track.key, track.mtime_ns, track.size),
    ).fetchone() is not None


def save_results(conn: sqlite3.Connection, results, *, only_errors=False) -> tuple[int, int, int, int]:
    saved = failed = deferred = silent = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for track, vector, error in results:
            try:
                unchanged = Track.read(track.path) == track
            except OSError as exc:
                log(f"Skipped: {exc}")
                deferred += 1
                continue
            if not unchanged:
                log(f"Changed during indexing, will retry: {track.path}")
                deferred += 1
                continue
            if isinstance(error, SilentTrack):
                if only_errors:
                    accepted = conn.execute(
                        "DELETE FROM tracks WHERE path_key = ? AND error IS NOT NULL", (track.key,)
                    ).rowcount
                else:
                    conn.execute("""
                        DELETE FROM tracks WHERE path_key = ? AND
                            (mtime_ns <> ? OR size <> ? OR error IS NOT NULL)
                    """, (track.key, track.mtime_ns, track.size))
                    accepted = lookup(conn, track.key) is None
                if accepted:
                    conn.execute("INSERT OR REPLACE INTO silent_tracks VALUES (?, ?, ?, ?)",
                                 (track.key, str(track.path), track.mtime_ns, track.size))
                    silent += 1
                else:
                    deferred += 1
                continue
            if cached_silence(conn, track):
                deferred += 1
                continue
            if only_errors:
                cursor = conn.execute("""
                    UPDATE tracks SET path = ?, mtime_ns = ?, size = ?, embedding = ?, error = ?
                    WHERE path_key = ? AND error IS NOT NULL
                """, (str(track.path), track.mtime_ns, track.size, vector, error, track.key))
            else:
                cursor = conn.execute("""
                    INSERT INTO tracks (path_key, path, mtime_ns, size, embedding, error)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (path_key) DO UPDATE SET
                        path = excluded.path, mtime_ns = excluded.mtime_ns, size = excluded.size,
                        embedding = excluded.embedding, error = excluded.error
                    WHERE tracks.mtime_ns <> excluded.mtime_ns OR tracks.size <> excluded.size
                        OR tracks.embedding IS NULL
                """, (track.key, str(track.path), track.mtime_ns, track.size, vector, error))
            if cursor.rowcount == 0:
                deferred += 1
                continue
            conn.execute("DELETE FROM silent_tracks WHERE path_key = ?", (track.key,))
            if error is None:
                saved += 1
            else:
                failed += 1
                log(f"Failed: {track.path}: {error}")
    return saved, failed, deferred, silent


def index(
    conn: sqlite3.Connection, roots: list[Path], embedder: Embedder, workers: int,
    retry_errors: bool,
) -> dict:
    walk_errors = 0

    def report_walk_error(exc: OSError) -> None:
        nonlocal walk_errors
        walk_errors += 1
        log(f"Could not scan: {exc}")

    result = index_paths(conn, walk_audio(roots, report_walk_error), embedder, workers, retry_errors)
    return {**result, "walk_errors": walk_errors}


def index_paths(
    conn: sqlite3.Connection, paths: Iterable[Path], embedder: Embedder, workers: int,
    retry_errors: bool, *, only_errors=False, on_progress=None,
) -> dict:
    stats = {
        "examined": 0, "indexed": 0, "failed": 0, "unchanged": 0,
        "known_errors": 0, "deferred": 0, "silent": 0,
    }
    started = last_report = monotonic()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for batch in batched(paths, min(32, 4 * workers)):
            pending = {}
            for path in batch:
                stats["examined"] += 1
                try:
                    track = Track.read(path)
                except OSError as exc:
                    log(f"Skipped: {exc}")
                    stats["deferred"] += 1
                    continue
                row = lookup(conn, track.key)
                if track.key in pending or (only_errors and (row is None or row[3] is None)):
                    stats["unchanged"] += 1
                    continue
                if row is None and cached_silence(conn, track):
                    stats["unchanged"] += 1
                    continue
                if row and row[:2] == (track.mtime_ns, track.size):
                    if row[3] is None:
                        stats["unchanged"] += 1
                        continue
                    if not retry_errors:
                        stats["known_errors"] += 1
                        continue
                pending[track.key] = track
            try:
                results = list(pool.map(lambda track: analyze(embedder, track), pending.values()))
            except KeyboardInterrupt:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            if results:
                saved, failed, deferred, silent = save_results(conn, results, only_errors=only_errors)
                stats["indexed"] += saved
                stats["failed"] += failed
                stats["deferred"] += deferred
                stats["silent"] += silent
            if monotonic() - last_report >= 5:
                log(f'{stats["examined"]} examined, {stats["indexed"]} indexed, {stats["failed"]} failed')
                if on_progress is not None:
                    on_progress(stats["examined"], stats["indexed"])
                last_report = monotonic()
    return {**stats, "seconds": round(monotonic() - started, 3)}


def embedding_batches(conn, selection, parameters=(), *, report=None):
    if report is not None:
        total, = conn.execute("SELECT count(*) " + selection, parameters).fetchone()
        if total:
            report(f"Index scan 0% (0/{total} candidates examined).")
        else:
            report("No indexed candidates to examine.")
    examined, next_percent = 0, 25
    cursor = conn.execute("SELECT t.id, t.embedding " + selection, parameters)
    while rows := cursor.fetchmany(SEARCH_BATCH_SIZE):
        yield rows
        if report is not None and total:
            examined += len(rows)
            percent = 100 * examined // total
            if percent >= next_percent:
                report(f"Index scan {percent}% ({examined}/{total} candidates examined).")
                next_percent = (percent // 25 + 1) * 25


def load_similarity_paths(conn: sqlite3.Connection, manifest: Path) -> None:
    conn.execute("CREATE TEMP TABLE similarity_paths (path_key TEXT PRIMARY KEY) WITHOUT ROWID")
    with manifest.open(encoding="utf-8-sig") as stream:
        paths = (Path(line.rstrip("\n")) for line in stream)
        conn.executemany("INSERT OR IGNORE INTO similarity_paths VALUES (?)",
                         ((path_key(path),) for path in paths if path.is_absolute()))


def ranked_neighbors(conn: sqlite3.Connection, query: np.ndarray, omit_key: str, limit: int | None,
                     *, report=None, filtered=False) -> Iterator[Neighbor]:
    best = []
    batches = []
    selection = "FROM tracks t WHERE t.embedding IS NOT NULL AND t.path_key <> ?"
    if filtered:
        # Resolve keys through the covering index before reading embeddings in row order.
        selection += """
            AND t.id IN (
                SELECT ix.id FROM similarity_paths p CROSS JOIN tracks ix ON ix.path_key = p.path_key
            )
        """
    for rows in embedding_batches(conn, selection, (omit_key,), report=report):
        ids = np.fromiter((row[0] for row in rows), dtype=np.int64, count=len(rows))
        matrix = np.frombuffer(b"".join(row[1] for row in rows), dtype="<f4").reshape(-1, DIMENSIONS)
        scores = np.einsum("ij,j->i", matrix, query)
        if limit is None:
            batches.append((ids, scores))
        else:
            order = np.lexsort((ids, -scores))[:limit]
            best.extend((-float(scores[i]), int(ids[i])) for i in order)
            best = sorted(best)[:limit]
    if batches:
        # Keep only scores and IDs for the full ranking. Read paths as results are consumed.
        ids = np.concatenate([batch_ids for batch_ids, _ in batches])
        scores = np.concatenate([batch_scores for _, batch_scores in batches])
        order = np.lexsort((ids, -scores))
        return neighbor_rows(conn, ((-float(scores[i]), int(ids[i])) for i in order))
    return neighbor_rows(conn, best)


def neighbor_rows(conn, ranking):
    for negative_score, row_id in ranking:
        path, = conn.execute("SELECT path FROM tracks WHERE id = ?", (row_id,)).fetchone()
        yield Neighbor(path, min(1.0, max(-1.0, -negative_score)))


def neighbors(conn: sqlite3.Connection, query: np.ndarray, omit_key: str, limit: int, *, report=None) -> list[Neighbor]:
    return list(ranked_neighbors(conn, query, omit_key, limit, report=report))
