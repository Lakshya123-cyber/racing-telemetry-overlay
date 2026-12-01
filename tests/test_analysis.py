import json
from pathlib import Path
import tempfile
import unittest

from analysis import SessionStore, SessionCapture, comparison_insight
from coaching import LiveCoach
from storage import load_settings
from telemetry import Sample, SessionInfo


def driving(now, lap=1, clock=0, last=None, valid=True, distance=None, **extra):
    info = SessionInfo(lap=lap, lap_time=clock, last_lap_time=last, lap_valid=valid,
                       distance=distance, track="Test circuit", car="Test car", **extra)
    return Sample(now, int(now * 100), .8, 0, 0, .3, .1, 150, "LIVE", "acc", info)


def captured_laps(store):
    """Three short synthetic laps, each sampled continuously at 20 Hz."""
    capture = SessionCapture(store)
    now = 100.0
    for lap, duration in enumerate((6.0, 6.1, 5.9), 1):
        for index in range(round(duration * 20)):
            sample = driving(now, lap, index / 20, (6, 6.1)[lap - 2] if lap > 1 else None,
                             distance=index / (duration * 20), track_length=3000)
            capture.observe("LIVE", sample, None, now)
            now += .05
    sample = driving(now, 4, 0, 5.9, distance=0, track_length=3000)
    capture.observe("LIVE", sample, None, now)
    capture.finish("Test finish", now)
    return capture.latest


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.store = SessionStore(":memory:")
        self.capture = SessionCapture(self.store)

    def tearDown(self):
        self.store.close()

    def test_complete_laps_use_game_timing_and_consistency(self):
        sid = captured_laps(self.store)
        report = self.store.report(sid)
        self.assertEqual(report["complete_laps"], 3)
        self.assertEqual(report["valid_laps"], 3)
        self.assertEqual(report["best_lap"]["number"], 3)
        self.assertEqual(report["best_lap"]["lap_time"], 5.9)
        self.assertGreater(report["consistency"], 98)
        self.assertEqual(report["sample_count"], 361)

    def test_partial_and_invalid_laps_are_excluded(self):
        samples = [driving(10, 1, 30), driving(10.1, 2, 0, 60),
                   driving(10.2, 2, .1, 60, valid=False), driving(10.3, 3, 0, 61)]
        for sample in samples:
            self.capture.observe("LIVE", sample, None, sample.timestamp)
        self.capture.finish("Finish", 11)
        report = self.store.report(self.capture.latest)
        self.assertEqual(report["complete_laps"], 1)
        self.assertEqual(report["valid_laps"], 0)
        self.assertIsNone(report["best_lap"])
        self.assertIsNone(report["consistency"])

    def test_pause_stays_in_session_and_garage_reset_keeps_laps(self):
        for sample in (driving(10), driving(10.1, 2, 0, 60)):
            self.capture.observe("LIVE", sample, None, sample.timestamp)
        sid = self.capture.active
        self.capture.observe("PAUSED", None, None, 100)
        self.capture.observe("PAUSED", None, None, 200)
        self.assertEqual(self.capture.active, sid)
        self.capture.observe("LIVE", driving(201, 2, .1, 60), None, 201)
        reset = SessionInfo(lap=1, lap_time=0)
        self.capture.observe("IN MENUS", None, reset, 202)
        self.assertEqual(self.capture.active, sid)
        self.capture.observe("IN MENUS", None, reset, 205)
        report = self.store.report(sid)
        self.assertIsNone(self.capture.active)
        self.assertEqual(report["best_lap"]["lap_time"], 60)
        self.assertLess(report["active_seconds"], 1)

    def test_finish_flag_and_red_flag_resume(self):
        self.capture.observe("LIVE", driving(10), None, 10)
        self.capture.observe("SESSION ENDED", None, None, 11, "red")
        self.assertIsNotNone(self.capture.active)
        self.capture.observe("SESSION ENDED", None, None, 12, "checkered")
        self.assertIsNone(self.capture.active)
        self.assertTrue(self.store.report(self.capture.latest)["complete"])

    def test_finish_metadata_finalizes_crossed_lap_and_gaps_stay_partial(self):
        self.capture.observe("LIVE", driving(10), None, 10)
        self.capture.observe("SESSION ENDED", None, SessionInfo(lap=2, lap_time=0, last_lap_time=86.392), 10.1)
        self.assertEqual(self.store.report(self.capture.latest)["best_lap"]["lap_time"], 86.392)
        self.capture.observe("LIVE", driving(20), None, 20)
        self.capture.observe("LIVE", driving(25, 1, 5), None, 25)
        self.capture.observe("LIVE", driving(25.1, 2, 0, 60), None, 25.1)
        self.capture.finish("Finish", 26)
        self.assertIsNone(self.store.report(self.capture.latest)["best_lap"])

    def test_flashback_removes_superseded_points_and_invalidates_partial(self):
        for sample in (driving(10, 1, 20), driving(10.1, 1, 21), driving(10.2, 1, 10)):
            self.capture.observe("LIVE", sample, None, sample.timestamp)
        self.capture.observe("LIVE", driving(10.3, 2, 0, 60), None, 10.3)
        self.capture.finish("Finish", 11)
        report = self.store.report(self.capture.latest)
        self.assertEqual(len(self.store.points(report["id"], 1)), 1)
        self.assertIsNone(report["best_lap"])

    def test_missing_lap_metadata_still_records_inputs(self):
        sample = Sample(10, 1, 1, .8, .2, None, .1, 120, "LIVE", "ams2")
        self.capture.observe("LIVE", sample, None, 10)
        self.capture.finish("Game closed", 11)
        report = self.store.report(self.capture.latest)
        self.assertEqual(report["sample_count"], 1)
        self.assertEqual(report["laps"], [])
        self.assertIsNone(report["ffb_limit_percent"])
        self.assertIsNone(report["best_lap"])

    def test_new_car_splits_capture(self):
        self.capture.observe("LIVE", driving(10, uid="one"), None, 10)
        first = self.capture.active
        self.capture.observe("LIVE", driving(11, uid="two"), None, 11)
        self.assertNotEqual(first, self.capture.active)
        self.assertTrue(self.store.report(first)["complete"])
        self.assertEqual([event for event, _ in self.capture.events], ["started", "finished", "started"])

    def test_file_history_survives_restart_and_marks_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sessions.sqlite3"
            store = SessionStore(path)
            sid = captured_laps(store)
            interrupted = store.create("lmu", False, SessionInfo())
            store.close()
            reopened = SessionStore(path)
            try:
                self.assertEqual(reopened.report(sid)["valid_laps"], 3)
                self.assertEqual(reopened.report(interrupted)["reason"], "Application interrupted")
            finally:
                reopened.close()

    def test_braking_comparison_requires_matched_zones(self):
        reference = [{"distance": d, "brake": brake} for d, brake in ((.1, 0), (.2, 1), (.3, 0), (.6, 1))]
        selected = [{**p, "distance": p["distance"] - .01} for p in reference]
        self.assertIn("30 m earlier", comparison_insight(reference, selected, 3000))
        self.assertIn("Not enough", comparison_insight(reference[:2], selected[:2], 3000))

    def test_analysis_preferences_validate_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({"auto_report": False, "coaching": False,
                                        "voice_volume": 101, "coach_interval": 0, "auto_capture": "no"}))
            settings = load_settings(path)
            self.assertFalse(settings["auto_report"])
            self.assertFalse(settings["coaching"])
            self.assertTrue(settings["auto_capture"])
            self.assertEqual(settings["voice_volume"], 45)
            self.assertEqual(settings["coach_interval"], 20)


class CoachTests(unittest.TestCase):
    def test_cues_are_rate_limited_and_pause_cancels_visible_advice(self):
        coach = LiveCoach(20)
        cues = []
        from dataclasses import replace
        for index in range(1400):
            sample = replace(driving(index / 20), throttle=.5, brake=.5)
            cue = coach.process(sample)
            if cue:
                cues.append((sample.timestamp, cue))
        self.assertEqual([cue.category for _, cue in cues], ["overlap", "overlap"])
        self.assertGreaterEqual(cues[1][0] - cues[0][0], 60)
        coach.pause()
        self.assertIsNone(coach.cue)
        self.assertEqual(len(coach.history), 0)

    def test_unavailable_ffb_and_clean_inputs_do_not_produce_warnings(self):
        from dataclasses import replace
        coach = LiveCoach()
        for index in range(400):
            self.assertIsNone(coach.process(replace(driving(index / 20), ffb=None)))
        cue = coach.process(driving(20), {"full": True, "valid": True, "time": 86.392})
        self.assertEqual(cue.category, "lap")
        self.assertIn("1:26.392", cue.text)
