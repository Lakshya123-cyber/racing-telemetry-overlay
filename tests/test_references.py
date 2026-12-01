from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from analysis import SessionStore
from references import LivePerformance, load_reference
from telemetry import Sample, SessionInfo


def reference_session(store, duration=40, *, game="acc", track="Test circuit", car="Test car",
                      demo=False, valid=True, full=True, missing=False, length=2000):
    info = SessionInfo(track=track, car=car, track_length=length)
    sid = store.create(game, demo, info)
    for index in range(round(duration * 20)):
        clock = index / 20
        distance = clock / duration
        corner = .6 <= distance < .8
        point_info = replace(info, lap=1, lap_time=clock, distance=None if missing else distance, lap_valid=valid)
        sample = Sample(100 + clock, index, .1 if corner else 1, .7 if corner else 0,
                        0, .3, .3 if corner else 0, 180, "DEMO" if demo else "LIVE", game, point_info)
        store.add_point(sid, sample, clock)
    store.save_lap(sid, 1, duration, valid, full, True)
    store.update(sid, complete=1, ended="test", active_seconds=duration)
    store.commit()
    return sid


def live(now=200, lap=2, clock=5, distance=.1, valid=True, speed=180, **kwargs):
    info = SessionInfo(lap=lap, lap_time=clock, distance=distance, lap_valid=valid,
                       track="Test circuit", car="Test car", track_length=2000)
    return Sample(now, int(now * 20), 1, 0, 0, .3, 0, speed, "LIVE", "acc", replace(info, **kwargs))


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.store = SessionStore(":memory:")

    def tearDown(self):
        self.store.close()

    def test_personal_best_persists_and_sessions_and_cars_are_separate(self):
        first = reference_session(self.store, 40)
        slower = reference_session(self.store, 42)
        reference_session(self.store, 30, car="Other car")
        reference_session(self.store, 29, game="lmu")
        reference_session(self.store, 28, demo=True)
        reference_session(self.store, 27, track="Other circuit")
        self.assertEqual(load_reference(self.store, slower).session_id, first)
        self.assertEqual(load_reference(self.store, slower, "session_best").session_id, slower)

    def test_invalid_partial_and_gapped_candidates_cannot_be_references(self):
        good = reference_session(self.store, 40)
        reference_session(self.store, 35, valid=False)
        reference_session(self.store, 34, full=False)
        reference_session(self.store, 33, missing=True)
        gapped = reference_session(self.store, 32)
        self.store.db.execute("DELETE FROM points WHERE session_id=? AND lap_time>5 AND lap_time<7", (gapped,))
        backward = reference_session(self.store, 31)
        self.store.db.execute("UPDATE points SET distance=.1 WHERE session_id=? AND lap_time>10 AND lap_time<11", (backward,))
        self.assertEqual(load_reference(self.store, backward).session_id, good)

    def test_live_delta_interpolates_at_distance_and_marks_invalid_unavailable(self):
        sid = reference_session(self.store)
        performance = LivePerformance(self.store)
        performance.update(live(clock=5.1, distance=.123), sid)
        self.assertAlmostEqual(performance.delta, 5.1 - .123 * 40, places=6)
        performance.update(live(200.05, clock=5.15, valid=False), sid)
        self.assertIsNone(performance.delta)
        performance.update(live(200.1, clock=5.2, valid=True), sid)
        self.assertIsNone(performance.delta)  # Invalidity is sticky until the next lap.

    def test_flashback_and_gaps_block_delta_until_a_new_lap(self):
        sid = reference_session(self.store)
        performance = LivePerformance(self.store)
        performance.update(live(clock=10, distance=.25), sid)
        performance.update(live(200.1, clock=8, distance=.2), sid)
        self.assertIsNone(performance.delta)
        performance.update(live(200.2, lap=3, clock=0, distance=0), sid)
        self.assertAlmostEqual(performance.delta, 0)
        performance.update(live(202, lap=3, clock=1, distance=.02), sid)
        self.assertIsNone(performance.delta)

    def test_pause_resume_does_not_invent_a_gap(self):
        sid = reference_session(self.store)
        performance = LivePerformance(self.store)
        performance.update(live(), sid)
        performance.pause()
        self.assertIsNone(performance.delta)
        performance.update(live(500, clock=5.1, distance=.125), sid)
        self.assertAlmostEqual(performance.delta, .1)
        performance.pause(interrupted=True)
        performance.update(live(600, clock=5.2, distance=.13), sid)
        self.assertIsNone(performance.delta)

    def test_missing_metadata_and_track_length_mismatch_are_unavailable(self):
        reference_session(self.store)
        other = reference_session(self.store, 42, length=4000, missing=True)
        self.assertIsNone(load_reference(self.store, other))
        unknown = self.store.create("acc", False, SessionInfo())
        self.assertIsNone(load_reference(self.store, unknown))
        performance = LivePerformance(self.store)
        performance.update(live(distance=None), other)
        self.assertIsNone(performance.delta)

    def test_previous_valid_reference_in_report_precedes_selected_lap(self):
        sid = reference_session(self.store)
        points = self.store.points(sid, 1)
        self.store.save_lap(sid, 2, 41, True, True, True)
        for point in points:
            sample = live(300 + point["lap_time"], lap=2, clock=point["lap_time"] * 41 / 40, distance=point["distance"])
            self.store.add_point(sid, sample, point["elapsed"] + 40)
        self.assertIsNone(load_reference(self.store, sid, "previous_valid", before_lap=1))
        self.assertEqual(load_reference(self.store, sid, "previous_valid", before_lap=2).number, 1)
        self.assertEqual(load_reference(self.store, sid, "previous_valid").number, 2)

    def test_f1_formula_identification_limits_references_to_current_session(self):
        reference_session(self.store, 35, game="f125", car="F1")
        current = reference_session(self.store, 40, game="f125", car="F1")
        self.assertEqual(load_reference(self.store, current).session_id, current)

    def test_reference_restored_from_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            store = SessionStore(path)
            first = reference_session(store)
            store.close()
            store = SessionStore(path)
            try:
                second = reference_session(store, 42)
                self.assertEqual(load_reference(store, second).session_id, first)
            finally:
                store.close()

    def test_prediction_shortens_with_speed_and_stops_before_braking(self):
        sid = reference_session(self.store)
        reference = load_reference(self.store, sid)
        normal = reference.communication_window(.1, 180)
        fast = reference.communication_window(.1, 270)
        self.assertGreater(normal, fast)
        self.assertGreater(normal, 10)
        self.assertLess(reference.communication_window(.59, 180), 1)
        self.assertEqual(reference.communication_window(.65, 180), 0)
        self.assertIsNone(reference.communication_window(None, 180))
