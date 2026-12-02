import os
import json
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Overlay, WIDTH, HEIGHT, trace_path
from telemetry import Sample
from autodetect import Detection


class OverlayTests(unittest.TestCase):
    def test_graph_coalesces_flat_inputs_without_losing_spikes_or_gaps(self):
        history = [Sample(index / 20, index, 1 if index == 4 else 0, 0, 0, None, 0) for index in range(10)]
        path = trace_path(history, "throttle", .5, 3)
        self.assertLess(path.elementCount(), len(history))
        self.assertEqual(min(path.elementAt(index).y for index in range(path.elementCount())), 25)
        flat = trace_path([Sample(index / 20, index, .5, 0, 0, None, 0) for index in range(10)], "throttle", .5, 3)
        self.assertEqual(flat.elementCount(), 2)
        gap = trace_path([history[0], history[1], Sample(1, 20, 1, 0, 0, None, 0)], "throttle", 1, 3)
        self.assertEqual(sum(gap.elementAt(index).isMoveTo() for index in range(gap.elementCount())), 2)

    def test_render_requests_are_capped_without_reducing_telemetry_polling(self):
        self.window.reader.start = 100
        with patch.object(self.window, "update") as redraw, patch.object(self.window.reader, "poll", wraps=self.window.reader.poll) as poll:
            for index in range(63):
                with patch("app.time.monotonic", return_value=100 + index * .016):
                    self.window.tick()
            self.assertEqual(poll.call_count, 63)
            self.assertLessEqual(redraw.call_count, 31)
            self.assertGreaterEqual(redraw.call_count, 28)

    def test_hide_hotkey_preserves_automatic_recording(self):
        self.window.tick()
        sid = self.window.capture.active
        before = len(self.window.session_store.points(sid))
        self.window.toggle_overlay()
        self.assertFalse(self.window.isVisible())
        origin = time.monotonic()
        for index in range(20):
            with patch("app.time.monotonic", return_value=origin + index / 20):
                self.window.tick()
        self.assertEqual(self.window.capture.active, sid)
        self.assertGreater(len(self.window.session_store.points(sid)), before)
        self.assertFalse(self.window.isVisible())
        self.window.toggle_overlay()
        self.assertTrue(self.window.isVisible())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.window = Overlay(demo=True, settings_path=Path(self.directory.name) / "settings.json")
        self.window.show()
        self.window.timer.stop()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.directory.cleanup()

    def test_demo_render_and_resize(self):
        self.window.tick()
        self.assertIsNotNone(self.window.sample)
        self.assertEqual(self.window.reader.status, "DEMO")
        self.window.change_setting("scale", 1.5)
        self.assertEqual(self.window.width(), round(WIDTH * 1.5))
        image = self.window.grab().toImage()
        self.assertFalse(image.isNull())
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(image.pixelColor(60, 60).alpha(), 0)
        self.assertTrue(self.window.settings_path.exists())

    def test_drag_moves_window(self):
        original = self.window.pos()
        QTest.mousePress(self.window, Qt.MouseButton.LeftButton, pos=QPoint(100, 70))
        target = original + QPoint(150, 100)  # Pointer moved by (50, 30).
        event = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(150, 100), QPointF(target),
                            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.window, event)
        QTest.mouseRelease(self.window, Qt.MouseButton.LeftButton, pos=QPoint(150, 100))
        self.assertEqual(self.window.pos(), original + QPoint(50, 30))

    def test_lock_unlock_and_inversion(self):
        self.window.hotkeys.failed = []
        self.window.toggle_lock()
        self.assertTrue(self.window.locked)
        self.window.reveal()
        self.assertFalse(self.window.locked)
        now = time.monotonic()
        sample = Sample(now, 1, 1, .4, .25, -.4, .5, 150, "DEMO")
        self.window.change_setting("invert_steering", True)
        with patch.object(self.window.reader, "poll", return_value=sample):
            self.window.tick()
        self.assertEqual(self.window.sample.steering, -.5)

    def test_position_restored_after_restart(self):
        destination = QPoint(35, 210)
        self.window.move(destination)
        self.app.processEvents()
        self.window.close()
        self.window = Overlay(demo=True, settings_path=Path(self.directory.name) / "settings.json")
        self.window.show()
        self.window.timer.stop()
        self.app.processEvents()
        self.assertEqual(self.window.pos(), destination)

    def test_position_saved_without_waiting_for_exit(self):
        destination = QPoint(90, 225)
        self.window.move(destination)
        QTest.qWait(300)
        saved = json.loads(self.window.settings_path.read_text())
        self.assertEqual((saved["x"], saved["y"]), (destination.x(), destination.y()))

    def test_record_and_shutdown(self):
        with patch("app.ROOT", Path(self.directory.name)):
            self.window.toggle_record()
            self.window.tick()
            self.assertTrue(self.window.recorder.active)
            self.assertEqual(self.window.recorder.rows, 1)
            path = self.window.recorder.path
            self.window.close()
            self.assertFalse(self.window.recorder.active)
            self.assertIn("DEMO", path.read_text())

    def test_stale_readouts_clear(self):
        self.window.sample = Sample(time.monotonic() - 3, 1, 1, 1, 1, 1, 1)
        with patch.object(self.window.reader, "poll", return_value=None):
            self.window.tick()
        self.assertIsNone(self.window.sample)

    def test_game_switch_closes_previous_source_and_restores_selection(self):
        previous = self.window.reader
        destination = QPoint(85, 150)
        self.window.move(destination)
        self.app.processEvents()
        self.window.tick()
        with patch.object(previous, "close") as close_previous:
            self.window.select_game("ams2")
            close_previous.assert_called_once()
        self.assertFalse(self.window.demo)
        self.assertEqual(self.window.game, "ams2")
        self.assertIsNone(self.window.sample)
        self.assertFalse(self.window.history)
        self.assertEqual(self.window.pos(), destination)
        self.window.close()
        self.window = Overlay(settings_path=Path(self.directory.name) / "settings.json")
        self.window.show()
        self.window.timer.stop()
        self.assertEqual(self.window.game, "ams2")
        self.assertEqual(self.window.pos(), destination)
        self.assertTrue(self.window.auto_game)  # Normal launch always returns to auto.

    def test_unavailable_ffb_renders_and_game_switch_finishes_recording(self):
        self.window.sample = Sample(time.monotonic(), 1, .8, .2, 0, None, -.5, game="f125")
        self.assertFalse(self.window.grab().isNull())
        with patch("app.ROOT", Path(self.directory.name)):
            self.window.toggle_record()
            self.window.tick()
            old_path = self.window.recorder.path
            self.window.select_game("lmu")
            self.assertFalse(self.window.recorder.active)
            self.assertEqual(self.window.game, "lmu")
            self.assertIn("DEMO", old_path.read_text())

    def test_one_app_automatically_follows_launches_switches_and_exits(self):
        created = []
        class Reader:
            status = "LIVE"
            def __init__(self, game):
                self.game = game
                self.closed = False
                created.append(self)
            def poll(self, now):
                return Sample(now, 1, .8, .2, 0, None, -.5, game=self.game)
            def close(self):
                self.closed = True
        destination = self.window.pos()
        detections = [Detection(frozenset()), Detection(frozenset({"acc"}), "acc"),
                      Detection(frozenset({"acc", "ams2"}), "ams2"),
                      Detection(frozenset()), Detection(frozenset({"lmu"}), "lmu")]
        with patch.object(self.window.detector, "scan", side_effect=detections), \
             patch("app.make_reader", side_effect=lambda game, port: Reader(game)), \
             patch("app.time.monotonic", return_value=100) as clock:
            self.window.select_game("auto")
            self.assertIsNone(self.window.active_game)
            for now, expected in ((102, "acc"), (104, "ams2"), (106, None), (108, "lmu")):
                clock.return_value = now
                self.window.tick()
                self.assertEqual(self.window.active_game, expected)
                self.assertTrue(self.window.auto_game)
                self.assertEqual(self.window.pos(), destination)
                if expected:
                    self.assertEqual(self.window.sample.game, expected)
                    self.assertEqual(len(self.window.history), 1)
                else:
                    self.assertIsNone(self.window.sample)
                    self.assertFalse(self.window.history)
            self.assertTrue(created[0].closed)
            self.assertTrue(created[1].closed)
            self.assertFalse(created[2].closed)

    def test_transient_detection_failure_keeps_existing_source(self):
        self.window.select_game("acc")
        reader = self.window.reader
        self.window.auto_game = True
        self.window.next_detection = 0
        with patch.object(self.window.detector, "scan", side_effect=OSError("temporary failure")):
            self.window.detect_game(time.monotonic())
        self.assertIs(self.window.reader, reader)
        self.assertEqual(self.window.active_game, "acc")

    def test_moza_range_drives_wheel_and_csv_without_changing_saved_fallback(self):
        self.window.settings["rotation"] = 540
        self.window.select_game("f125")
        now = time.monotonic()
        sample = Sample(now, 1, .8, .2, 0, None, .5, game="f125")
        with patch.object(self.window.steering_range.reader, "poll", return_value=320), \
             patch.object(self.window.reader, "poll", return_value=sample), \
             patch("app.ROOT", Path(self.directory.name)):
            self.window.toggle_record()
            with patch.object(self.window.recorder, "write") as write:
                self.window.tick()
                self.assertEqual(write.call_args.args[1], 320)
            self.assertEqual(self.window.sample.degrees(self.window.steering_range.current("f125")), 80)
            self.assertEqual(self.window.settings["rotation"], 540)
            self.window.update_rotation_label()
            self.assertIn("320° (MOZA Pit House)", self.window.rotation_action.text())

    def test_auto_visibility_follows_live_session_pause_finish_and_restart(self):
        self.window.settings["moza_sync"] = False
        self.window.select_game("acc")
        self.assertFalse(self.window.isVisible())
        position = self.window.pos()
        # A stopped car still counts as driving; visibility is not speed-based.
        with patch("app.time.monotonic", return_value=100) as clock, \
             patch.object(self.window.reader, "poll") as poll:
            for now, state, live, visible in ((100, "LIVE", True, True), (100.1, "LIVE", False, True),
                                               (100.7, "LIVE", False, False), (101, "LIVE", True, True),
                                               (102, "PAUSED", False, False), (103, "LIVE", True, True),
                                               (104, "SESSION ENDED", False, False), (105, "LIVE", True, True)):
                clock.return_value = now
                self.window.reader.status = state
                poll.return_value = Sample(now, 1, 0, 0, 0, 0, 0, speed=0) if live else None
                self.window.tick()
                self.assertEqual(self.window.isVisible(), visible, (now, state))
                self.assertEqual(self.window.pos(), position)

    def test_hidden_overlay_has_temporary_tray_preview_and_persistent_override(self):
        self.window.settings["moza_sync"] = False
        self.window.select_game("acc")
        with patch("app.time.monotonic", return_value=100):
            self.window.reveal()
        self.window.sync_visibility(114)
        self.assertTrue(self.window.isVisible())
        self.window.sync_visibility(116)
        self.assertFalse(self.window.isVisible())
        self.window.set_auto_hide(False)
        self.assertTrue(self.window.isVisible())
        self.assertFalse(json.loads(self.window.settings_path.read_text())["auto_hide"])
        self.window.set_auto_hide(True)
        self.assertFalse(self.window.isVisible())

    def test_flag_strip_colors_checkerboard_and_clear_state(self):
        self.window.tick()
        self.window.flag_banner.flag = None
        baseline = self.window.grab().toImage()
        for flag, channel in (("red", "red"), ("blue", "blue"), ("green", "green")):
            self.window.flag_banner.flag = flag
            frame = self.window.grab().toImage()
            color = frame.pixelColor(70, 11)
            values = {"red": color.red(), "green": color.green(), "blue": color.blue()}
            self.assertEqual(max(values, key=values.get), channel)
            self.assertEqual(frame.pixelColor(70, 40), baseline.pixelColor(70, 40))
        self.window.flag_banner.flag = "yellow"
        color = self.window.grab().toImage().pixelColor(70, 11)
        self.assertGreater(color.red(), color.blue())
        self.assertGreater(color.green(), color.blue())
        self.window.flag_banner.flag = "checkered"
        frame = self.window.grab().toImage()
        self.assertGreater(frame.pixelColor(52, 9).lightness() - frame.pixelColor(46, 9).lightness(), 100)
        self.assertGreater(frame.pixelColor(46, 14).lightness() - frame.pixelColor(52, 14).lightness(), 100)

    def test_checkered_strip_precedes_auto_hide_and_clears_on_game_switch(self):
        self.window.settings["moza_sync"] = False
        self.window.select_game("acc")
        with patch("app.time.monotonic", return_value=100) as clock, \
             patch.object(self.window.reader, "poll") as poll:
            self.window.reader.status = "LIVE"
            self.window.reader.flag, self.window.reader.flag_time = "green", 100
            poll.return_value = Sample(100, 1, 0, 0, 0, 0, 0)
            self.window.tick()
            clock.return_value = 100.1
            self.window.reader.status = "SESSION ENDED"
            self.window.reader.flag, self.window.reader.flag_time = "checkered", 100.1
            poll.return_value = None
            self.window.tick()
            self.assertTrue(self.window.isVisible())
            self.assertEqual(self.window.flag_banner.flag, "checkered")
            clock.return_value = 103.2
            self.window.reader.flag_time = 103.2
            self.window.tick()
            self.assertFalse(self.window.isVisible())
            self.window.select_game("ams2")
            self.assertIsNone(self.window.flag_banner.flag)


if __name__ == "__main__":
    unittest.main()
