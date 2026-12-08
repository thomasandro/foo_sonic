"""Select varied neighbors from a bounded shortlist, using local audio tags."""

from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import batched
import json
from pathlib import Path
import re
import subprocess
import unicodedata
from uuid import UUID

import numpy as np

from .audio import decoder_binary, duration_from_probe
from .catalog import Neighbor


CANDIDATE_LIMIT = 200
TRACK_LIMIT = 20
MAX_TRACK_LIMIT = 100
ARTIST_LIMIT = 2
ALBUM_LIMIT = 1
TAG_BATCH_SIZE = 24
DUPLICATE_SCORE = 0.99
UNTAGGED_DUPLICATE_SCORE = 0.9995
DUPLICATE_DURATION = 2


def tag_key(value: str) -> str:
    return unicodedata.normalize("NFKC", " ".join(value.split())).casefold()


@dataclass(frozen=True)
class Recording:
    artist: str = ""
    title: str = ""
    album: str = ""
    album_artist: str = ""
    musicbrainz_id: UUID | None = None
    duration: float | None = None

    @property
    def album_key(self) -> tuple[str, str] | None:
        credit = self.album_artist or self.artist
        return (credit, self.album) if credit and self.album else None


def recording_from_probe(details: dict) -> Recording:
    tags = {}
    for section in (details.get("format", {}), *details.get("streams", [])):
        tags.update({re.sub(r"[\W_]+", "", key.casefold()): tag_key(value)
                     for key, value in section.get("tags", {}).items() if value.strip()})
    recording_id = tags.get("musicbrainzrecordingid") or tags.get("musicbrainztrackid")
    try:
        recording_id = UUID(recording_id) if recording_id else None
    except ValueError:
        recording_id = None
    return Recording(tags.get("artist", ""), tags.get("title", ""), tags.get("album", ""),
                     tags.get("albumartist", ""), recording_id, duration_from_probe(details))


def read_recording(path: Path, ffprobe: str) -> Recording | None:
    try:
        with path.open("rb") as stream:
            if not stream.read(1):
                return None
    except OSError:
        return None

    formats = ([], ["-f", "mp3"]) if path.suffix.lower() == ".mp3" else ([],)
    for input_options in formats:
        try:
            result = subprocess.run(
                [ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0",
                 "-show_entries", "format=duration:format_tags:stream=duration:stream_tags",
                 "-of", "json", *input_options, str(path)],
                capture_output=True, timeout=5, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return recording_from_probe(json.loads(result.stdout.decode("utf-8", "replace")))
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
    return Recording()


def same_recording(left: Recording, left_vector: np.ndarray, right: Recording, right_vector: np.ndarray) -> bool:
    if left.musicbrainz_id is not None and right.musicbrainz_id is not None:
        return left.musicbrainz_id == right.musicbrainz_id
    if left.title and right.title and left.title != right.title:
        return False
    if left.artist and right.artist and left.artist != right.artist:
        return False
    if left.duration is None or right.duration is None or abs(left.duration - right.duration) > DUPLICATE_DURATION:
        return False
    complete_tags = left.title and right.title and left.artist and right.artist
    threshold = DUPLICATE_SCORE if complete_tags else UNTAGGED_DUPLICATE_SCORE
    return float(left_vector @ right_vector) >= threshold


def select_discovery(source: Path, source_vector: np.ndarray,
                     candidates: Iterable[tuple[Neighbor, np.ndarray]], *, limit: int = TRACK_LIMIT,
                     fill: bool = False) -> list[Neighbor]:
    ffprobe = decoder_binary("ffprobe")
    if not ffprobe:
        raise ValueError("Discovery requires FFprobe to read artist and album tags.")
    artists, albums = Counter(), Counter()
    result, reserve, seen = [], [], []
    seed = read_recording(source, ffprobe)
    if seed is not None:
        seen.append((seed, source_vector))

    with ThreadPoolExecutor(max_workers=4) as workers:
        for batch in batched(candidates, TAG_BATCH_SIZE):
            records = workers.map(lambda item: read_recording(Path(item[0].path), ffprobe), batch)
            for (match, vector), record in zip(batch, records):
                if record is None:
                    continue
                album = record.album_key
                capped = ((record.artist and artists[record.artist] >= ARTIST_LIMIT) or
                          (album is not None and albums[album] >= ALBUM_LIMIT))
                if capped and (not fill or len(result) + len(reserve) >= limit):
                    continue
                if any(same_recording(record, vector, other, other_vector) for other, other_vector in seen):
                    continue
                seen.append((record, vector))
                if capped:
                    reserve.append(match)
                    continue
                result.append(match)
                if record.artist:
                    artists[record.artist] += 1
                if album is not None:
                    albums[album] += 1
                if len(result) >= limit:
                    return result
    return result + reserve[:limit - len(result)]
