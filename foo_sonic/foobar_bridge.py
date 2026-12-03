"""Run a search or update for the windowless foobar2000 component."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import runpy
import sqlite3
import sys
import traceback


DEFAULT_INDEX_WORKERS = 4


def index_library(database: Path, manifest: Path, output: Path, *,
                  create=False, fallback=None, workers=DEFAULT_INDEX_WORKERS) -> None:
    from .audio import Embedder
    from .catalog import AUDIO_EXTENSIONS, index_paths, open_catalog

    if not create and not database.is_file():
        raise ValueError(f"The existing SQLite index could not be found: {database}")
    skipped = 0

    def audio_paths(stream):
        nonlocal skipped
        for line in stream:
            path = Path(line.rstrip("\n"))
            if path.is_absolute() and path.suffix.lower() in AUDIO_EXTENSIONS:
                yield path
            else:
                skipped += 1

    embedder = Embedder(Path("data/musicnn_embedding.onnx"), fallback=fallback)
    with manifest.open(encoding="utf-8-sig") as stream, open_catalog(database, write=True, create=create) as connection:
        totals = index_paths(connection, audio_paths(stream), embedder, workers=workers, retry_errors=False)
    fields = ("examined", "indexed", "unchanged", "failed", "known_errors", "deferred")
    with output.open("x", encoding="ascii") as summary:
        print(*(totals[field] for field in fields), skipped, totals["silent"], file=summary)


def index_status(database: Path, manifest: Path, output: Path) -> None:
    from contextlib import closing
    from itertools import batched
    from .catalog import AUDIO_EXTENSIONS, catalogue_counts, has_silence_table, open_catalog, path_key

    skipped = 0

    def library_keys(stream):
        nonlocal skipped
        for line in stream:
            path = Path(line.rstrip("\n"))
            if not path.is_absolute() or path.suffix.lower() not in AUDIO_EXTENSIONS:
                skipped += 1
                continue
            yield path_key(path),

    exists = database.is_file()
    connection = open_catalog(database) if exists else closing(sqlite3.connect(":memory:"))
    with connection as conn, manifest.open(encoding="utf-8-sig") as stream:
        conn.execute("BEGIN")
        conn.execute("CREATE TEMP TABLE library_paths (key TEXT PRIMARY KEY) WITHOUT ROWID")
        for batch in batched(library_keys(stream), 4096):
            conn.executemany("INSERT OR IGNORE INTO library_paths VALUES (?)", batch)
        silent = library_silent = 0
        if exists:
            # Count and list within the same snapshot while other batches may be committed.
            indexed, failed, silent = catalogue_counts(conn)
            library_indexed, library_failed, pending = conn.execute("""
                SELECT count(t.id) - count(t.error), count(t.error), count(*) - count(t.id)
                FROM library_paths l LEFT JOIN tracks t ON t.path_key = l.key
            """).fetchone()
            if has_silence_table(conn):
                library_silent, = conn.execute("""
                    SELECT count(*) FROM library_paths l JOIN silent_tracks s ON s.path_key = l.key
                    WHERE NOT EXISTS (SELECT 1 FROM tracks t WHERE t.path_key = l.key)
                """).fetchone()
                pending -= library_silent
            errors = conn.execute(
                "SELECT path, error FROM tracks WHERE error IS NOT NULL ORDER BY id LIMIT 500"
            ).fetchall()
        else:
            indexed = failed = library_indexed = library_failed = 0
            pending, = conn.execute("SELECT count(*) FROM library_paths").fetchone()
            errors = []

    with output.open("x", encoding="utf-8", newline="\n") as summary:
        print(int(exists), indexed, failed, library_indexed, library_failed, pending, skipped, len(errors),
              silent, library_silent,
              file=summary)
        for filename, reason in errors:
            path = Path(filename)
            try:
                available = path.is_file()
            except OSError:
                available = False
            # A single line per error keeps this protocol independent of the original decoder log format.
            safe_path = filename.replace("\t", " ").replace("\n", " ").replace("\r", " ")
            safe_reason = " ".join(reason.split())
            print(int(available), safe_path, safe_reason, sep="\t", file=summary)


def retry_failed(database: Path, output: Path, *, fallback=None, workers=DEFAULT_INDEX_WORKERS) -> None:
    from .audio import Embedder
    from .catalog import index_paths, open_catalog

    with open_catalog(database, write=True, create=False) as conn:
        conn.execute("CREATE TEMP TABLE retry_queue AS SELECT path FROM tracks WHERE error IS NOT NULL")
        total, = conn.execute("SELECT count(*) FROM retry_queue").fetchone()
        print("Retry progress", total, 0, 0, flush=True)
        indexed = failed = deferred = unchanged = silent = 0
        if total:
            paths = (Path(path) for path, in conn.execute("SELECT path FROM retry_queue"))
            stats = index_paths(
                conn, paths, Embedder(Path("data/musicnn_embedding.onnx"), fallback=fallback),
                workers=workers, retry_errors=True,
                only_errors=True, on_progress=lambda examined, indexed: print(
                    "Retry progress", total, examined, indexed, flush=True
                ),
            )
            indexed, failed, deferred, unchanged, silent = (
                stats[key] for key in ("indexed", "failed", "deferred", "unchanged", "silent")
            )
    with output.open("x", encoding="ascii") as summary:
        print(total, indexed, failed, deferred, unchanged, silent, file=summary)


def journey_plan(database: Path, manifest: Path, model: Path, *,
                 minimum=None, maximum=None, duration_file=None, auto_max=None) -> list[Path]:
    from .journey import plan_journey

    tracks, counts, played = [], [], []
    with manifest.open(encoding="utf-8-sig") as stream:
        for row in stream:
            count, _, path = row.rstrip("\n").partition("\t")
            if count == "played":
                parts = path.split("\t")
                if len(parts) != 3 or not Path(parts[0]).is_absolute():
                    raise ValueError("Foo Sonic received an invalid previously played track.")
                played.append((Path(parts[0]), parts[1], parts[2]))
                continue
            if not count.isascii() or not count.isdecimal() or not Path(path).is_absolute():
                raise ValueError("Foo Sonic received an invalid journey plan.")
            tracks.append(Path(path))
            counts.append(int(count))
    if len(tracks) < 2 or counts[-1] != 0:
        raise ValueError("Foo Sonic received an invalid journey plan.")
    return plan_journey(
        database, tracks, counts[:-1], model,
        on_segment=lambda done: print("Journey segment", done, flush=True),
        bounds=(minimum, maximum), duration_file=duration_file, auto_max=auto_max, played=played,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--index", action="store_true")
    action.add_argument("--index-status", action="store_true")
    action.add_argument("--retry-failed", action="store_true")
    action.add_argument("--preview-cleanup", action="store_true")
    action.add_argument("--apply-cleanup", action="store_true")
    action.add_argument("--journey", type=Path, metavar="DESTINATION")
    action.add_argument("--journey-plan", action="store_true")
    action.add_argument("--discover", action="store_true")
    parser.add_argument("--create-index", action="store_true")
    parser.add_argument("--native-decoder", type=Path)
    parser.add_argument("--workers", type=int, choices=(1, 2, DEFAULT_INDEX_WORKERS))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--min-duration", type=int)
    parser.add_argument("--max-duration", type=int)
    parser.add_argument("--duration-metadata", type=Path)
    parser.add_argument("--auto-max", type=int)
    parser.add_argument("database", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    if args.auto_max is not None and not args.journey_plan:
        parser.error("--auto-max requires --journey-plan")
    if args.workers is not None and not (args.index or args.retry_failed):
        parser.error("--workers requires --index or --retry-failed")
    workers = args.workers if args.workers is not None else DEFAULT_INDEX_WORKERS
    with args.log.open("w", encoding="utf-8") as log, redirect_stdout(log), redirect_stderr(log):
        try:
            fallback = None
            if args.native_decoder is not None:
                from .native_audio import NativeDecoder

                fallback = NativeDecoder(args.native_decoder)
            if args.index:
                index_library(args.database, args.input, args.output, create=args.create_index,
                              fallback=fallback, workers=workers)
            elif args.index_status:
                index_status(args.database, args.input, args.output)
            elif args.retry_failed:
                retry_failed(args.database, args.output, fallback=fallback, workers=workers)
            elif args.preview_cleanup or args.apply_cleanup:
                from .cleanup import apply_cleanup, preview_cleanup

                cleanup = preview_cleanup if args.preview_cleanup else apply_cleanup
                cleanup(args.database, args.output, args.input)
            elif args.journey or args.journey_plan:
                from .audio import TrackError
                from .catalog import write_playlist
                from .journey import find_journey

                try:
                    model = Path("data/musicnn_embedding.onnx")
                    if args.journey_plan:
                        tracks = journey_plan(args.database, args.input, model, minimum=args.min_duration,
                                              maximum=args.max_duration, duration_file=args.duration_metadata,
                                              auto_max=args.auto_max)
                    else:
                        tracks = find_journey(args.database, args.input, args.journey, model)
                    write_playlist(args.output, map(str, tracks))
                except (TrackError, OSError, ValueError, sqlite3.Error) as exc:
                    print(exc, file=sys.stderr)
                    raise SystemExit(1) from None
            else:
                sys.argv[1:] = [
                    "--db", str(args.database), "similar", str(args.input), "--m3u8", str(args.output),
                ]
                if args.discover:
                    sys.argv.append("--discover")
                if args.limit is not None:
                    sys.argv.extend(("--limit", str(args.limit)))
                runpy.run_module("foo_sonic", run_name="__main__", alter_sys=True)
        except Exception:
            traceback.print_exc()
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
