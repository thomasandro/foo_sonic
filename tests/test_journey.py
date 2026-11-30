from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from foo_sonic.audio import DIMENSIONS
from foo_sonic.catalog import Track, open_catalog, save_results
from foo_sonic.foobar_bridge import journey_plan
from foo_sonic.journey import find_journey, plan_journey


class JourneyTests(unittest.TestCase):
    def indexed_tracks(self, count):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.database = folder / "journey.sqlite3"
        files, results = [], []
        for number, radians in enumerate(np.linspace(0, np.pi / 2, count)):
            path = folder / f"étape {number}.wav"
            path.write_bytes(b"test")
            vector = np.zeros(DIMENSIONS, dtype="<f4")
            vector[:2] = [np.cos(radians), np.sin(radians)]
            files.append(path)
            results.append((Track.read(path), vector.tobytes(), None))
        with open_catalog(self.database, write=True) as conn:
            save_results(conn, results)
        self.enterContext(patch("foo_sonic.journey.decoder_binary", return_value=None))
        return files

    def test_journey_in_both_directions(self):
        files = self.indexed_tracks(11)
        self.assertEqual(find_journey(self.database, files[0], files[-1], Path()), files)
        self.assertEqual(find_journey(self.database, files[-1], files[0], Path()), files[::-1])

    def test_sparse_journey_skips_a_missing_file(self):
        start, missing, stop, finish = self.indexed_tracks(4)
        missing.unlink()
        self.assertEqual(find_journey(self.database, start, finish, Path()), [start, stop, finish])

    def test_invalid_selection_and_no_intermediate_track(self):
        start, finish = self.indexed_tracks(2)
        with self.assertRaisesRegex(ValueError, "different tracks"):
            find_journey(self.database, start, start, Path())
        with self.assertRaisesRegex(ValueError, "not contain enough accessible tracks"):
            find_journey(self.database, start, finish, Path())

    def test_plan_keeps_track_order_and_different_counts(self):
        files = self.indexed_tracks(11)
        stops = [files[10], files[7], files[4], files[0]]
        progress = []
        result = plan_journey(self.database, stops, [1, 0, 2], Path(), on_segment=progress.append)
        self.assertEqual(len(result), 7)
        self.assertEqual([result[0], result[2], result[3], result[-1]], stops)
        self.assertEqual(len(set(result)), len(result))
        self.assertEqual(progress, [0, 1, 2])

    def test_plan_reports_a_gap_that_cannot_be_filled(self):
        first, _, last = self.indexed_tracks(3)
        with self.assertRaisesRegex(ValueError, "only 1 of 2 requested tracks"):
            plan_journey(self.database, [first, last], [2], Path())

    def test_plan_bridge_handles_unicode_and_zero_length_gaps(self):
        files = self.indexed_tracks(3)
        playlist_order = [files[2], files[0], files[1]]
        manifest = self.database.with_name("manifest.txt")
        manifest.write_text("".join(f"0\t{track}\n" for track in playlist_order), encoding="utf-8")
        self.assertEqual(journey_plan(self.database, manifest, Path()), playlist_order)

    def test_duration_filter_is_global_and_keeps_selected_tracks(self):
        files = self.indexed_tracks(11)
        stops = [files[0], files[5], files[10]]
        eligible = {files[2]: 50, files[8]: 60}
        manifest = self.database.with_name("durations.txt")
        manifest.write_text(
            "".join(f"{eligible.get(track, 70)}\t{track}\n" for track in files), encoding="utf-8",
        )
        result = plan_journey(
            self.database, stops, [1, 1], Path(), bounds=(50, 60), duration_file=manifest,
        )
        self.assertEqual(result[::2], stops)
        self.assertEqual(set(result[1::2]), set(eligible))

    def test_duration_filter_probes_uncached_candidates_and_rejects_unknown_lengths(self):
        first, long, candidate, unknown, last = self.indexed_tracks(5)
        lengths = {long: 100, candidate: 40}

        def inspect(path, _, probe_duration=False):
            return {"duration": lengths.get(path)} if probe_duration else {}

        with patch("foo_sonic.journey.audio_tags", side_effect=inspect):
            result = plan_journey(self.database, [first, last], [1], Path(), bounds=(None, 45))
            self.assertEqual(result, [first, candidate, last])
            with self.assertRaisesRegex(ValueError, "chosen duration range"):
                plan_journey(self.database, [first, last], [1], Path(), bounds=(110, None))

    def test_duration_filter_validates_the_bounds(self):
        first, last = self.indexed_tracks(2)
        with self.assertRaisesRegex(ValueError, "minimum track duration must not exceed"):
            plan_journey(self.database, [first, last], [0], Path(), bounds=(80, 70))
        with self.assertRaisesRegex(ValueError, "non-negative"):
            plan_journey(self.database, [first, last], [0], Path(), bounds=(-1, None))

    def test_auto_keeps_a_close_pair_direct(self):
        first, second, *_ = self.indexed_tracks(8)
        with patch("foo_sonic.journey.candidate_layers") as shortlist:
            result = plan_journey(self.database, [first, second], [9], Path(), auto_max=20)
        self.assertEqual(result, [first, second])
        shortlist.assert_not_called()

    def test_auto_honors_each_gap_cap_and_duration_range(self):
        files = self.indexed_tracks(13)
        stops = [files[0], files[1], files[-1]]
        duration_file = self.database.with_name("durations.txt")
        duration_file.write_text(
            "".join(f"{40 if track == files[6] else 80}\t{track}\n" for track in files),
            encoding="utf-8",
        )
        manifest = self.database.with_name("manifest.txt")
        manifest.write_text("".join(f"0\t{track}\n" for track in stops), encoding="utf-8")
        self.assertEqual(journey_plan(self.database, manifest, Path(), auto_max=0), stops)
        self.assertEqual(
            journey_plan(self.database, manifest, Path(), auto_max=1, maximum=60, duration_file=duration_file),
            [files[0], files[1], files[6], files[-1]],
        )
        self.assertEqual(
            journey_plan(self.database, manifest, Path(), auto_max=5, maximum=30, duration_file=duration_file),
            stops,
        )
        with self.assertRaisesRegex(ValueError, "Auto maximum"):
            journey_plan(self.database, manifest, Path(), auto_max=21)
