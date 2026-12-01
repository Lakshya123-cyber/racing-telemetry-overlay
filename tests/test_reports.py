import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from app import Overlay, HEIGHT
from analysis import SessionStore
from reports import ReportWindow
from storage import DEFAULTS
from test_analysis import captured_laps, driving
from test_references import reference_session, live


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_report_history_selection_channels_and_close_to_tray(self):
        store = SessionStore(":memory:")
        sid = captured_laps(store)
        window = ReportWindow(store, dict(DEFAULTS))
        try:
            window.open_session(sid)
            self.app.processEvents()
            self.assertEqual(window.metrics["best"].text(), "0:05.900")
            self.assertEqual(window.metrics["valid"].text(), "3 / 3")
            self.assertEqual(window.history.rowCount(), 1)
            window.lap_selector.setCurrentIndex(0)
            window.channel.setCurrentIndex(1)
            self.assertTrue(window.plot.distance_axis)
            self.assertEqual(window.plot.channel, "brake")
            self.assertFalse(window.grab().isNull())
            window.close()
            self.assertFalse(window.isVisible())
            self.assertEqual(store.report(sid)["sample_count"], 361)
        finally:
            window.hide()
            window.deleteLater()
            self.app.processEvents()
            store.close()

    def test_empty_report_and_settings_signal(self):
        store = SessionStore(":memory:")
        window = ReportWindow(store, dict(DEFAULTS))
        received = []
        window.setting_changed.connect(lambda key, value: received.append((key, value)))
        try:
            window.open_session(tab=3)
            window.controls["voice_coaching"].setChecked(False)
            self.assertEqual(received, [("voice_coaching", False)])
            self.assertFalse(window.latest_button.isEnabled())
            self.assertFalse(window.grab().isNull())
        finally:
            window.hide()
            window.deleteLater()
            self.app.processEvents()
            store.close()

    def test_overlay_finishes_opens_report_and_resumes_driving(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            window.timer.stop()
            window.demo = False
            window.auto_game = False
            window.reader.status = "LIVE"
            try:
                with patch.object(window.speech, "speak") as speak, patch.object(window.speech, "cancel") as cancel:
                    for index in range(101):
                        now = 100 + index / 20
                        with patch("app.time.monotonic", return_value=now), patch.object(window.reader, "poll", return_value=driving(now)):
                            window.tick()
                    sid = window.capture.active
                    window.reader.status = "PAUSED"
                    with patch("app.time.monotonic", return_value=106), patch.object(window.reader, "poll", return_value=None):
                        window.tick()
                    self.assertIsNone(window.report_window)
                    self.assertEqual(window.capture.active, sid)
                    self.assertTrue(cancel.called)
                    window.reader.status = "IN GARAGE"
                    for now in (107, 111):
                        with patch("app.time.monotonic", return_value=now), patch.object(window.reader, "poll", return_value=None):
                            window.tick()
                    self.assertFalse(window.isVisible())
                    self.assertIsNone(window.capture.active)
                    self.assertTrue(window.report_window.isVisible())
                    self.assertEqual(window.report_window.selected_id, sid)
                    window.reader.status = "LIVE"
                    with patch("app.time.monotonic", return_value=112), patch.object(window.reader, "poll", return_value=driving(112)):
                        window.tick()
                    self.assertTrue(window.isVisible())
                    self.assertFalse(window.report_window.isVisible())
                    self.assertNotEqual(window.capture.active, sid)
                    speak.assert_not_called()
                window.set_analysis_setting("coaching", False)
                window.set_analysis_setting("performance", False)
                self.assertEqual(window.height(), round(HEIGHT * window.settings["scale"]))
            finally:
                window.close()
                self.app.processEvents()

    def test_disabling_auto_report_keeps_history_available(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            window.timer.stop()
            try:
                captured_laps(window.session_store)
                window.set_analysis_setting("auto_report", False)
                window.open_report()
                self.assertEqual(window.report_window.history.rowCount(), 1)
                window.report_window.controls["coaching"].setChecked(False)
                self.assertFalse(window.settings["coaching"])
                self.assertEqual(window.height(), HEIGHT + 24)
            finally:
                window.close()
                self.app.processEvents()

    def test_reference_settings_update_live_delta_and_persist(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            window = Overlay(demo=True, settings_path=path)
            window.timer.stop()
            window.demo = False
            window.auto_game = False
            window.reader.status = "LIVE"
            reference_session(window.session_store)
            try:
                with patch.object(window.reader, "poll", return_value=live()), patch("app.time.monotonic", return_value=200):
                    window.tick()
                self.assertAlmostEqual(window.performance.delta, 1)
                window.open_report(tab=3)
                selector = window.report_window.controls["reference_mode"]
                selector.setCurrentIndex(selector.findData("session_best"))
                self.assertEqual(window.report_window.reference_selector.currentData(), "session_best")
                with patch.object(window.reader, "poll", return_value=live(200.05, clock=5.05)), patch("app.time.monotonic", return_value=200.05):
                    window.tick()
                self.assertIsNone(window.performance.delta)
                self.assertEqual(json.loads(path.read_text())["reference_mode"], "session_best")
                self.assertFalse(window.grab().isNull())
            finally:
                window.close()
                self.app.processEvents()

    def test_lap_boundary_without_input_packet_refreshes_reference_on_next_sample(self):
        from telemetry import SessionInfo
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            window.timer.stop()
            window.demo = False
            window.auto_game = False
            window.reader.status = "LIVE"
            reference_session(window.session_store, 42)
            try:
                with patch.object(window.speech, "speak"):
                    for index in range(800):
                        now = 200 + index / 20
                        point = live(now, lap=1, clock=index / 20, distance=index / 800)
                        with patch.object(window.reader, "poll", return_value=point), patch("app.time.monotonic", return_value=now):
                            window.tick()
                    window.reader.session_info = SessionInfo(lap=2, lap_time=0, last_lap_time=40, lap_valid=True,
                        distance=0, track="Test circuit", car="Test car", track_length=2000)
                    with patch.object(window.reader, "poll", return_value=None), patch("app.time.monotonic", return_value=240):
                        window.tick()
                    self.assertIsNotNone(window.pending_lap_event)
                    self.assertTrue(window.coach.history)
                    with patch.object(window.reader, "poll", return_value=live(240.05, lap=2, clock=.05, distance=.00125)), patch("app.time.monotonic", return_value=240.05):
                        window.tick()
                    self.assertEqual(window.performance.reference.lap_time, 40)
                    self.assertEqual(window.performance.last_lap, 40)
                    self.assertIsNone(window.pending_lap_event)
            finally:
                window.close()
                self.app.processEvents()
