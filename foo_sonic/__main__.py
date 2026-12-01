"""Command-line entry point."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np

from .audio import Embedder, TrackError, download_model
from .catalog import Track, catalogue_counts, index, log, lookup, neighbors, open_catalog, path_key, write_playlist
from .discovery import CANDIDATE_LIMIT, MAX_TRACK_LIMIT, TRACK_LIMIT, select_discovery


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="foo_sonic", description="Local music similarity for foobar2000.")
    cli.add_argument("--db", type=Path, default=Path("data/sonic.sqlite3"))
    cli.add_argument("--model", type=Path, default=Path("data/musicnn_embedding.onnx"))
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("model", help="download and verify the pinned MusiCNN model")
    build = commands.add_parser("index", help="index audio files and folders incrementally")
    build.add_argument("roots", type=Path, nargs="+")
    build.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    build.add_argument("--retry-errors", action="store_true")
    commands.add_parser("status", help="count indexed tracks and cached errors")
    search = commands.add_parser("similar", help="find the closest indexed tracks")
    search.add_argument("source", type=Path)
    search.add_argument("--limit", type=int, choices=range(1, MAX_TRACK_LIMIT + 1), default=TRACK_LIMIT,
                        metavar="N", help=f"number of matches, 1–{MAX_TRACK_LIMIT} (default: {TRACK_LIMIT})")
    search.add_argument("--discover", action="store_true", help="vary artists and albums among similar tracks")
    search.add_argument("--json", action="store_true", help="emit JSON rather than text")
    search.add_argument("--m3u8", type=Path, help="create a playlist for foobar2000")
    return cli


def search_catalog(args: argparse.Namespace) -> None:
    source = args.source.absolute()
    if not source.is_file():
        raise ValueError(f"Seed is not an accessible file: {source}")
    seed = Track.read(source)
    with open_catalog(args.db) as conn:
        conn.execute("BEGIN")
        cached = lookup(conn, seed.key)
        if cached and cached[:2] == (seed.mtime_ns, seed.size) and cached[2] is not None:
            query = np.frombuffer(cached[2], dtype="<f4")
        else:
            query = Embedder(args.model).embed(seed.path)
        limit = max(CANDIDATE_LIMIT, args.limit * 10) if args.discover else args.limit
        matches = neighbors(conn, query, seed.key, limit=limit)
        if args.discover:
            candidates = [(match, np.frombuffer(lookup(conn, path_key(Path(match.path)))[2], dtype="<f4"))
                          for match in matches]
    if args.discover:
        matches = select_discovery(source, query, candidates, limit=args.limit)
    if args.m3u8:
        write_playlist(args.m3u8, (match.path for match in matches))
    if args.json:
        print(json.dumps([asdict(match) for match in matches], ensure_ascii=False))
    else:
        for rank, match in enumerate(matches, start=1):
            print(f"{rank:2d}. {match.score:.4f}  {match.path}")
        if not matches:
            log("No indexed neighbors found.")


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command == "model":
            download_model(args.model)
            print(f"Verified model: {args.model}")
        elif args.command == "index":
            roots = [path.absolute() for path in args.roots]
            for root in roots:
                if not (root.is_dir() or root.is_file()):
                    raise ValueError(f"Source is not an accessible file or folder: {root}")
            embedder = Embedder(args.model)
            with open_catalog(args.db, write=True) as conn:
                results = index(conn, roots, embedder, args.workers, args.retry_errors)
            print(json.dumps(results))
        elif args.command == "status":
            with open_catalog(args.db) as conn:
                indexed, failed, silent = catalogue_counts(conn)
            print(json.dumps({"indexed": indexed, "failed": failed, "silent": silent}))
        elif args.command == "similar":
            search_catalog(args)
    except KeyboardInterrupt:
        log("Interrupted. Committed batches are available on the next run.")
        return 130
    except (TrackError, OSError, ValueError, sqlite3.Error, ImportError) as exc:
        log(f"foo_sonic: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
