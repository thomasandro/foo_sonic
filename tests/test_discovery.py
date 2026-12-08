from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from foo_sonic.catalog import Neighbor
from foo_sonic.discovery import Recording, recording_from_probe, select_discovery


class DiscoveryTests(unittest.TestCase):
    def test_deduplication_and_caps_keep_distinct_versions_eligible(self):
        seed = Recording("alpha", "song", "debut", duration=180)
        files = {
            "seed": seed,
            "copy": Recording("alpha", "song", "compilation", duration=181),
            "live": Recording("alpha", "song (live)", "live", duration=181),
            "remix": Recording("alpha", "song (remix)", "remixes", duration=181),
            "third_alpha": Recording("alpha", "other", "later", duration=220),
            "beta": Recording("beta", "one", "anthology", "various artists"),
            "gamma": Recording("gamma", "two", "anthology", "various artists"),
            "different_album": Recording("gamma", "three", "anthology"),
            "missing": None,
            "unlabelled_one": Recording(),
            "unlabelled_two": Recording(),
        }
        vector = np.array([1.0, 0.0])
        candidates = [(Neighbor(name, 1.0), vector) for name in files if name != "seed"]
        with (patch("foo_sonic.discovery.decoder_binary", return_value="ffprobe"),
              patch("foo_sonic.discovery.read_recording", side_effect=lambda path, _: files[path.name])):
            actual = select_discovery(Path("seed"), vector, candidates)
        self.assertEqual([match.path for match in actual],
                         ["live", "remix", "beta", "different_album", "unlabelled_one", "unlabelled_two"])

    def test_probe_reads_common_tag_spellings_and_preserves_version_titles(self):
        recording = recording_from_probe({
            "format": {"duration": "180.4", "tags": {"ARTIST": "  Écho ", "ALBUM": "Disque"}},
            "streams": [{"tags": {"title": "Morceau (Live)", "ALBUM ARTIST": "Écho",
                                  "MusicBrainz Track Id": "45ae7584-793d-4636-8a0b-3d66f095927d"}}],
        })
        self.assertEqual(recording.artist, "écho")
        self.assertEqual(recording.title, "morceau (live)")
        self.assertEqual(recording.album_key, ("écho", "disque"))
        self.assertEqual(recording.duration, 180.4)
        self.assertEqual(str(recording.musicbrainz_id), "45ae7584-793d-4636-8a0b-3d66f095927d")

    def test_results_respect_the_requested_limit_in_score_order(self):
        vector = np.array([1.0, 0.0])
        candidates = [(Neighbor(f"track {i}", 1 - i / 100), vector) for i in range(35)]
        with (patch("foo_sonic.discovery.decoder_binary", return_value="ffprobe"),
              patch("foo_sonic.discovery.read_recording", return_value=Recording())):
            actual = select_discovery(Path("seed"), vector, candidates)
            fewer = select_discovery(Path("seed"), vector, candidates, limit=3)
            more = select_discovery(Path("seed"), vector, candidates, limit=30)
        self.assertEqual(actual, [match for match, _ in candidates[:20]])
        self.assertEqual(fewer, [match for match, _ in candidates[:3]])
        self.assertEqual(more, [match for match, _ in candidates[:30]])

    def test_filtered_discovery_refills_from_the_same_artist_without_duplicate_recordings(self):
        records = {
            "seed": Recording(title="seed"),
            "first": Recording("artist", "track 1", "album", duration=180),
            "copy": Recording("artist", "track 1", "other album", duration=181),
            "second": Recording("artist", "track 2", "album"),
            "third": Recording("artist", "track 3", "album"),
            "diverse": Recording("another artist", "track 4", "new album"),
        }
        vector = np.array([1.0, 0.0])
        ranked = ((Neighbor(name, 1.0), vector) for name in records if name != "seed")
        with (patch("foo_sonic.discovery.decoder_binary", return_value="ffprobe"),
              patch("foo_sonic.discovery.read_recording", side_effect=lambda path, _: records[path.name])):
            matches = select_discovery(Path("seed"), vector, ranked, limit=4, fill=True)
        self.assertEqual([match.path for match in matches], ["first", "diverse", "second", "third"])
