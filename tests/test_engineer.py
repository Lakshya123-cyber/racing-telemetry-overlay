from dataclasses import replace
import unittest

from analysis import SessionStore
from coaching import Cue
from engineer import DriverWorkload, VoiceScheduler
from references import load_reference
from test_references import reference_session, live


class WorkloadTests(unittest.TestCase):
    def test_requires_stability_and_detects_braking_corrections_flags_and_gaps(self):
        workload = DriverWorkload()
        for index in range(30):
            state = workload.update(live(index / 20))
        self.assertTrue(state.stable)
        self.assertEqual(workload.update(replace(live(1.5), brake=.6)).level, "high")
        self.assertFalse(workload.update(live(1.55)).stable)
        self.assertEqual(workload.update(replace(live(1.6), steering=.4)).level, "high")
        self.assertEqual(workload.update(live(1.65), "yellow").level, "unknown")
        self.assertEqual(workload.update(live(5)).level, "unknown")


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.store = SessionStore(":memory:")
        sid = reference_session(self.store)
        self.reference = load_reference(self.store, sid)
        self.scheduler = VoiceScheduler()

    def tearDown(self):
        self.store.close()

    def settle(self, start=0, distance=.1):
        for index in range(30):
            self.scheduler.process(live(start + index / 20, distance=distance), None, self.reference)

    def test_waits_until_low_workload_then_speaks_and_interrupts_for_braking(self):
        cue = Cue("Try a smoother brake release.", "release", 8)
        sample = replace(live(0, distance=.3), brake=.8)
        self.assertIsNone(self.scheduler.process(sample, cue, self.reference))
        spoken = None
        for index in range(1, 32):
            result = self.scheduler.process(live(index / 20), None, self.reference)
            spoken = result or spoken
        self.assertEqual(spoken, cue)
        self.assertIsNotNone(self.scheduler.speaking_until)
        self.scheduler.process(replace(live(1.6), brake=.6), None, self.reference)
        self.assertTrue(self.scheduler.interrupt)
        self.assertIsNone(self.scheduler.speaking_until)

    def test_short_windows_and_missing_references_suppress_voice(self):
        self.settle(distance=.59)
        cue = Cue("Check your throttle and brake overlap.", "overlap", 10)
        self.assertIsNone(self.scheduler.process(live(1.5, distance=.59), cue, self.reference))
        self.assertEqual(self.scheduler.status, "Waiting for a longer straight")
        self.assertIsNone(self.scheduler.process(live(1.55), None, None))
        self.assertEqual(self.scheduler.status, "Waiting for a reference")

    def test_expired_cues_are_dropped_and_muting_clears_the_queue(self):
        cue = Cue("Review the gain.", "ffb", 0)
        self.scheduler.process(live(0), cue, None)
        self.scheduler.process(live(30), None, self.reference)
        self.assertFalse(self.scheduler.pending)
        self.scheduler.process(live(30.05), Cue("Check overlap.", "overlap", 40), self.reference)
        self.scheduler.process(live(30.1), None, self.reference, enabled=False)
        self.assertFalse(self.scheduler.pending)
        self.assertEqual(self.scheduler.status, "Voice muted")

    def test_priority_cooldowns_and_pause(self):
        self.scheduler.process(live(0), Cue("Long coast detected.", "coast", 8), None)
        self.scheduler.process(live(.05), Cue("New session best.", "lap", 8), None)
        spoken = None
        for index in range(2, 32):
            spoken = self.scheduler.process(live(index / 20), None, self.reference) or spoken
        self.assertEqual(spoken.category, "lap")
        self.scheduler.process(live(1.6), None, self.reference, "yellow")
        self.assertTrue(self.scheduler.interrupt)
        for index in range(33, 180):
            self.assertIsNone(self.scheduler.process(live(index / 20), None, self.reference))
        self.scheduler.pause()
        self.assertFalse(self.scheduler.pending)
        self.assertIsNone(self.scheduler.speaking_until)
