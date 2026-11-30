import os
import sys
import unittest

from autodetect import Detection, GameDetector, PROCESS_GAMES, choose_game


class SelectionTests(unittest.TestCase):
    def test_waiting_then_launch_then_exit(self):
        self.assertIsNone(choose_game(Detection(frozenset())))
        self.assertEqual(choose_game(Detection(frozenset({"f125"}))), "f125")
        self.assertIsNone(choose_game(Detection(frozenset()), "f125", frozenset({"f125"})))

    def test_follow_foreground_when_two_games_are_running(self):
        running = frozenset({"acc", "ams2"})
        self.assertEqual(choose_game(Detection(running, "ams2"), "acc", running), "ams2")
        self.assertEqual(choose_game(Detection(running, "acc"), "ams2", running), "acc")

    def test_no_flapping_when_overlay_or_desktop_has_focus(self):
        running = frozenset({"acc", "lmu"})
        self.assertEqual(choose_game(Detection(running), "lmu", running), "lmu")

    def test_newly_opened_game_and_closed_current_game(self):
        running = frozenset({"acc", "lmu"})
        self.assertEqual(choose_game(Detection(running), "acc", frozenset({"acc"})), "lmu")
        self.assertEqual(choose_game(Detection(frozenset({"acc"})), "lmu", running), "acc")

    def test_bootstrappers_and_other_simulators_do_not_match(self):
        for name in ("ac.exe", "start_protected_game.exe", "pluginsadapter.exe", "steam.exe"):
            self.assertNotIn(name, PROCESS_GAMES)

    @unittest.skipUnless(sys.platform == "win32", "Windows native enumeration")
    def test_real_snapshot_detects_this_process(self):
        detector = GameDetector()
        self.assertIn(os.getpid(), detector.processes())
        result = detector.scan()
        self.assertTrue(result.running <= {"acc", "f125", "ams2", "lmu"})


if __name__ == "__main__":
    unittest.main()
