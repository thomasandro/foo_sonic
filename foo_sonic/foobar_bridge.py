"""Run a search or update for the windowless foobar2000 component."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import runpy
import sqlite3
import sys
import traceback


def index_library(database: Path, manifest: Path, output: Path, *, create=False) -> None:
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

    embedder = Embedder(Path("data/musicnn_embedding.onnx"))
    with manifest.open(encoding="utf-8-sig") as stream, open_catalog(database, write=True, create=create) as connection:
        totals = index_paths(connection, audio_paths(stream), embedder, workers=4, retry_errors=False)
    fields = ("examined", "indexed", "unchanged", "failed", "known_errors", "deferred")
    with output.open("x", encoding="ascii") as summary:
        print(*(totals[field] for field in fields), skipped, file=summary)


def journey_plan(database: Path, manifest: Path, model: Path, *,
                 minimum=None, maximum=None, duration_file=None) -> list[Path]:
    from .journey import plan_journey

    tracks, counts = [], []
    with manifest.open(encoding="utf-8-sig") as stream:
        for row in stream:
            count, _, path = row.rstrip("\n").partition("\t")
            if not count.isascii() or not count.isdecimal() or not Path(path).is_absolute():
                raise ValueError("Foo Sonic received an invalid journey plan.")
            tracks.append(Path(path))
            counts.append(int(count))
    if len(tracks) < 2 or counts[-1] != 0:
        raise ValueError("Foo Sonic received an invalid journey plan.")
    return plan_journey(
        database, tracks, counts[:-1], model,
        on_segment=lambda done: print("Journey segment", done, flush=True),
        bounds=(minimum, maximum), duration_file=duration_file,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--index", action="store_true")
    action.add_argument("--journey", type=Path, metavar="DESTINATION")
    action.add_argument("--journey-plan", action="store_true")
    parser.add_argument("--create-index", action="store_true")
    parser.add_argument("--min-duration", type=int)
    parser.add_argument("--max-duration", type=int)
    parser.add_argument("--duration-metadata", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    with args.log.open("w", encoding="utf-8") as log, redirect_stdout(log), redirect_stderr(log):
        try:
            if args.index:
                index_library(args.database, args.input, args.output, create=args.create_index)
            elif args.journey or args.journey_plan:
                from .audio import TrackError
                from .catalog import write_playlist
                from .journey import find_journey

                try:
                    model = Path("data/musicnn_embedding.onnx")
                    if args.journey_plan:
                        tracks = journey_plan(args.database, args.input, model, minimum=args.min_duration,
                                              maximum=args.max_duration, duration_file=args.duration_metadata)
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
                runpy.run_module("foo_sonic", run_name="__main__", alter_sys=True)
        except Exception:
            traceback.print_exc()
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
