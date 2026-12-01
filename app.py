"""Racing telemetry overlay for ACC, F1 25, AMS2, and LMU. Use --demo to preview."""
from __future__ import annotations

import argparse
from collections import deque
from dataclasses import replace
import math
import os
import sqlite3
from pathlib import Path
import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, QLockFile
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontDatabase, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QInputDialog, QMenu, QMessageBox,
                               QSystemTrayIcon, QWidget)

from storage import ROOT, Recorder, load_settings, save_settings
from telemetry import DemoReader, Sample, clamp
from games import GAME_NAMES, IdleReader, make_reader, setup_help
from autodetect import GameDetector, choose_game
from steering import SteeringRange
from raceflags import FlagBanner
from analysis import SessionStore, SessionCapture
from coaching import LiveCoach
from speech import Speech
from reports import ReportWindow
from references import LivePerformance
from engineer import VoiceScheduler
from windows import Hotkeys, OverlayStack, set_click_through

GREEN = QColor("#29e34f")
RED = QColor("#ff424b")
AMBER = QColor("#f5bb54")
WHITE = QColor("#e5eaf0")
MUTED = QColor("#8994a1")
WIDTH, HEIGHT = 690, 136
GRAPH_TOP, GRAPH_HEIGHT = 25, 90


def font(size, bold=False):
    f = QFont("Segoe UI")
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def label(p, x, y, w, h, text, color=MUTED, size=10, bold=False,
          align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter):
    p.setFont(font(size, bold))
    p.setPen(color)
    p.drawText(QRectF(x, y, w, h), align, text)


class Overlay(QWidget):
    def __init__(self, demo=False, settings_path=None, game=None):
        super().__init__()
        # The Windows offscreen Qt plugin may not enumerate installed fonts.
        # Register system fonts in that case so saved previews remain readable.
        if sys.platform == "win32" and "Segoe UI" not in QFontDatabase.families():
            directory = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            for name in ("segoeui.ttf", "segoeuib.ttf"):
                QFontDatabase.addApplicationFont(str(directory / name))
        self.settings_path = settings_path or ROOT / "settings.json"
        self.settings = load_settings(self.settings_path)
        self.auto_game = not demo and game in (None, "auto")
        self.game = game if game in GAME_NAMES else self.settings["game"]
        self.active_game = None if self.auto_game else self.game
        self.detector = GameDetector()
        self.previous_running = frozenset()
        self.next_detection = 0.0
        self.settings["game"] = self.game
        self.steering_range = SteeringRange(self.settings)
        self.demo = demo
        self.reader = DemoReader() if demo else IdleReader(
        ) if self.auto_game else make_reader(self.game, self.settings["udp_port"])
        self.recorder = Recorder()
        self.history = deque(maxlen=2400)
        self.sample = None
        self.flag_banner = FlagBanner()
        self.locked = False
        self.drag_offset = None
        self.error = ""
        self.analysis_error = ""
        try:
            self.session_store = SessionStore(self.settings_path.parent / "sessions" / "telemetry.sqlite3")
        except (OSError, sqlite3.Error) as exc:
            self.session_store = SessionStore(":memory:")
            self.analysis_error = f"Session history is temporary: {exc}"
        self.capture = SessionCapture(self.session_store)
        self.coach = LiveCoach(self.settings["coach_interval"])
        self.performance = LivePerformance(self.session_store, self.settings["reference_mode"])
        self.engineer = VoiceScheduler(self.settings["coach_interval"])
        self.speech = Speech(self.settings_path.parent / "sessions" / "voice.log")
        self.report_window = None
        self.pending_report = None
        self.pending_lap_event = None
        self.was_driving = False
        self.next_speech_check = 0.0
        self.capture_failed = False
        self.closing = False
        self.preview_until = 0.0
        self.restoring_position = True
        self.position_timer = QTimer(self)
        self.position_timer.setSingleShot(True)
        self.position_timer.setInterval(200)
        self.position_timer.timeout.connect(self.persist)
        self.setToolTip(
            "Drag to move · Right-click for settings · Ctrl+Alt+L to lock")
        self.setWindowTitle(self.caption())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.apply_scale(self.settings["scale"])
        self.move(self.settings["x"], self.settings["y"])
        if not any(self.frameGeometry().intersects(s.availableGeometry())
                   for s in QApplication.screens()):
            self.move(QApplication.primaryScreen().availableGeometry(
            ).topLeft() + QPointF(60, 60).toPoint())
        self.build_menu()
        self.tray = QSystemTrayIcon(self.make_icon(), self)
        self.tray.setToolTip(self.caption() + " • right-click for controls")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self.hotkeys = Hotkeys({"L": self.toggle_lock, "R": self.toggle_record,
                                "Q": self.close}, self)
        if self.hotkeys.failed:
            self.error = "Hotkey unavailable: " + \
                ", ".join("Ctrl+Alt+" + k for k in self.hotkeys.failed)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)
        self.window_stack = OverlayStack(self)
        self.restoring_position = False

    @staticmethod
    def make_icon():
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#18212d"))
        p.drawRoundedRect(QRectF(0, 0, 64, 64), 13, 13)
        p.setPen(QPen(GREEN, 5))
        path = QPainterPath(QPointF(10, 44))
        for x, y in [(22, 44), (28, 16), (41, 16), (46, 44), (54, 44)]:
            path.lineTo(x, y)
        p.drawPath(path)
        p.end()
        return QIcon(pixmap)

    def build_menu(self):
        self.menu = QMenu(self)
        self.menu.setStyleSheet("QMenu { background: #19212b; color: #e5eaf0; padding: 6px; }"
                                "QMenu::item { padding: 7px 20px; }"
                                "QMenu::item:selected { background: #303d4c; }")
        self.lock_action = self.menu.addAction(
            "Lock / click through    Ctrl+Alt+L", self.toggle_lock)
        self.lock_action.setCheckable(True)
        self.record_action = self.menu.addAction(
            "Record CSV    Ctrl+Alt+R", self.toggle_record)
        self.record_action.setCheckable(True)
        self.menu.addAction("Show overlay (15s preview)", self.reveal)
        self.menu.addAction("Performance report…", self.open_report)
        self.menu.addAction("Coaching & report settings…", lambda: self.open_report(tab=3))
        self.auto_hide_action = self.menu.addAction("Only show while driving")
        self.auto_hide_action.setCheckable(True)
        self.auto_hide_action.setChecked(self.settings["auto_hide"])
        self.auto_hide_action.toggled.connect(self.set_auto_hide)
        self.menu.addSeparator()
        game_menu = self.menu.addMenu("Game")
        for key, title in {"auto": "Automatic (detect running game)", **GAME_NAMES}.items():
            action = game_menu.addAction(title)
            action.setCheckable(True)
            action.setData(key)
            action.triggered.connect(
                lambda checked=False, g=key: self.select_game(g))
        game_menu.aboutToShow.connect(lambda: [a.setChecked(a.data() == (
            "auto" if self.auto_game else self.game)) for a in game_menu.actions()])
        self.menu.addAction("Game telemetry setup…", self.game_help)
        self.menu.addAction("F1 UDP port…", self.set_udp_port)
        self.menu.addSeparator()
        self.option_menu("Size", "scale", [
                         ("75%", .75), ("100%", 1.0), ("125%", 1.25), ("150%", 1.5), ("200%", 2.0)])
        self.option_menu("Graph history", "history", [
                         (f"{n} seconds", n) for n in (3, 5, 8, 12, 20, 30)])
        self.option_menu("Background opacity", "opacity", [
                         (f"{int(n * 100)}%", n) for n in (.3, .5, .7, .88, 1.0)])
        self.moza_action = self.menu.addAction("Follow MOZA Pit House steering range")
        self.moza_action.setCheckable(True)
        self.moza_action.setChecked(self.settings["moza_sync"])
        self.moza_action.toggled.connect(self.set_moza_sync)
        self.rotation_action = self.menu.addAction("")
        self.rotation_action.setEnabled(False)
        self.menu.aboutToShow.connect(self.update_rotation_label)
        self.menu.addAction("Fallback wheel rotation for this game…", self.set_rotation)
        for title, key in [("Invert steering direction", "invert_steering")]:
            action = self.menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(self.settings[key])
            action.toggled.connect(
                lambda value, k=key: self.change_setting(k, value))
        self.menu.addSeparator()
        self.menu.addAction("Open recordings folder", self.open_recordings)
        self.menu.addAction("Controls / help", self.help)
        self.menu.addAction("Quit    Ctrl+Alt+Q", self.close)

    def caption(self):
        if self.auto_game and self.active_game is None:
            return "Telemetry Overlay (Auto)"
        return f"{GAME_NAMES[self.game]} Telemetry Overlay" + (" (Auto)" if self.auto_game else "")

    def select_game(self, game):
        self.auto_game = game == "auto"
        if self.auto_game:
            self.previous_running = frozenset()
            self.next_detection = 0.0
            self.detect_game(time.monotonic())
        else:
            self.activate_game(game)
        self.setWindowTitle(self.caption())
        self.tray.setToolTip(self.caption() + " • right-click for controls")

    def detect_game(self, now):
        if not self.auto_game or now < self.next_detection:
            return
        self.next_detection = now + 1
        try:
            detection = self.detector.scan()
        except OSError:
            if self.active_game is None:
                self.reader.status = "GAME DETECTION UNAVAILABLE"
            return
        game = choose_game(detection, self.active_game, self.previous_running)
        self.previous_running = detection.running
        self.activate_game(game)
        if game is None:
            self.reader.status = "WAITING FOR GAME"

    def activate_game(self, game):
        if game == self.active_game and not self.demo:
            return
        if self.recorder.active:
            self.toggle_record()
            if self.recorder.active:
                return
        self.finish_capture("Game closed or changed")
        self.reader.close()
        self.active_game = game
        self.demo = False
        self.reader = make_reader(
            game, self.settings["udp_port"]) if game else IdleReader()
        self.history.clear()
        self.sample = None
        self.flag_banner.reset()
        if game:
            self.game = game
            self.settings["game"] = game
        self.steering_range.poll(time.monotonic(), game,
                                 enabled=self.settings["moza_sync"])
        self.setWindowTitle(self.caption())
        self.tray.setToolTip(self.caption() + " • right-click for controls")
        self.persist()
        self.sync_visibility(time.monotonic())
        self.update()

    def game_help(self):
        games = GAME_NAMES if self.auto_game and self.active_game is None else (
            self.game,)
        QMessageBox.information(self, "Game telemetry setup",
                                "\n\n".join(setup_help(game, self.settings["udp_port"]) for game in games))

    def set_udp_port(self):
        value, ok = QInputDialog.getInt(self, "F1 UDP port", "Match this port in F1's telemetry settings:",
                                        self.settings["udp_port"], 1024, 22025)
        if ok and value != self.settings["udp_port"]:
            self.settings["udp_port"] = value
            if self.active_game == "f125" and not self.demo:
                if self.recorder.active:
                    self.toggle_record()
                self.reader.close()
                self.reader = make_reader(self.game, value)
                self.history.clear()
                self.sample = None
            self.persist()

    def option_menu(self, title, key, values):
        menu = self.menu.addMenu(title)
        for title, value in values:
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setData(value)
            action.triggered.connect(
                lambda checked=False, k=key, v=value: self.change_setting(k, v))
        menu.aboutToShow.connect(lambda: [a.setChecked(
            a.data() == self.settings[key]) for a in menu.actions()])

    def change_setting(self, key, value):
        self.settings[key] = value
        if key == "scale":
            self.apply_scale(value)
        if key == "invert_steering":
            self.history.clear()
            self.sample = None
        self.persist()
        self.update()

    def apply_scale(self, scale):
        height = self.logical_height()
        self.setFixedSize(round(WIDTH * scale), round(height * scale))

    def logical_height(self):
        return HEIGHT + 24 * (self.settings["coaching"] + self.settings["performance"])

    def set_analysis_setting(self, key, value):
        self.settings[key] = value
        if key in ("coaching", "performance"):
            self.apply_scale(self.settings["scale"])
        if key == "coach_interval":
            self.coach.interval = value
            self.engineer.interval = value
        if key == "reference_mode":
            self.performance.set_mode(value)
            self.engineer.pause()
            self.speech.cancel()
            if self.report_window:
                self.report_window.sync_settings()
        if key == "voice_coaching" and not value:
            self.speech.cancel()
        if key == "auto_capture" and not value:
            self.finish_capture("Automatic capture disabled")
        if key == "auto_report" and not value:
            self.pending_report = None
        self.persist()
        self.update()

    def open_report(self, checked=False, *, tab=1, sid=None):
        if self.report_window is None:
            self.report_window = ReportWindow(self.session_store, self.settings)
            self.report_window.setWindowIcon(self.make_icon())
            self.report_window.setting_changed.connect(self.set_analysis_setting)
            self.report_window.test_voice.connect(self.test_voice)
            screen = self.screen() or QApplication.primaryScreen()
            area = screen.availableGeometry()
            self.report_window.setMinimumSize(min(820, area.width()), min(620, area.height()))
            self.report_window.resize(min(1060, area.width()), min(850, area.height()))
            self.report_window.move(area.center() - self.report_window.rect().center())
        self.report_window.voice_status.setText(self.analysis_error or self.speech.check() or "")
        screen = self.screen() or QApplication.primaryScreen()
        if self.report_window.screen() != screen:
            area = screen.availableGeometry()
            self.report_window.setMinimumSize(min(820, area.width()), min(620, area.height()))
            self.report_window.resize(min(self.report_window.width(), area.width()),
                                      min(self.report_window.height(), area.height()))
            self.report_window.move(area.center() - self.report_window.rect().center())
        self.report_window.open_session(sid, tab)

    def test_voice(self):
        self.speech.speak("Voice coaching is ready.", self.settings["voice_volume"])
        if self.report_window:
            self.report_window.voice_status.setText(self.speech.error or "Using the installed Windows voice.")

    def finish_capture(self, reason):
        try:
            self.capture.finish(reason, time.monotonic())
        except sqlite3.Error as exc:
            self.analysis_error = f"Session recording stopped: {exc}"
            self.capture_failed = True
        self.coach.pause()
        self.pending_lap_event = None
        self.performance.pause()
        self.engineer.pause()
        self.speech.cancel()

    def session_events(self):
        for event, sid in self.capture.events:
            if event == "started":
                self.coach.reset()
                self.pending_lap_event = None
                self.performance.reset()
                self.engineer.reset()
                self.speech.cancel()
                self.pending_report = None
                if self.report_window:
                    self.report_window.hide()
            elif event == "finished":
                self.pending_report = sid
        self.capture.events.clear()

    def set_rotation(self):
        value, ok = QInputDialog.getInt(self, "Steering calibration",
                                        f"{GAME_NAMES[self.game]} fallback lock-to-lock rotation (degrees):",
                                        self.steering_range.fallback(self.game), 90, 2520, 10)
        if ok:
            self.settings["rotation_by_game"][self.game] = value
            self.persist()
            self.update()

    def set_moza_sync(self, enabled):
        self.settings["moza_sync"] = enabled
        self.steering_range.poll(time.monotonic(), self.active_game,
                                 enabled=enabled and not self.demo)
        self.persist()
        self.update_rotation_label()
        self.update()

    def update_rotation_label(self):
        value = self.steering_range.current(self.game)
        source = self.steering_range.source(self.game)
        self.rotation_action.setText(f"Steering range: {value}° ({source})")

    def persist(self):
        self.position_timer.stop()
        self.settings.update(x=self.x(), y=self.y())
        try:
            save_settings(self.settings, self.settings_path)
        except OSError as exc:
            self.error = f"Settings could not be saved: {exc.strerror or exc}"

    def tick(self):
        now = time.monotonic()
        if now >= self.next_speech_check:
            self.next_speech_check = now + 1
            voice_error = self.speech.check()
            if voice_error and self.report_window:
                self.report_window.voice_status.setText(voice_error)
        self.detect_game(now)
        self.steering_range.poll(now, self.active_game,
                                 enabled=self.settings["moza_sync"] and not self.demo)
        sample = self.reader.poll(now)
        if sample:
            if sample.session is None:
                sample = replace(sample, session=getattr(self.reader, "session_info", None))
            if sample.game != self.game:
                sample = replace(sample, game=self.game)
            if self.settings["invert_steering"]:
                sample = replace(sample, steering=-sample.steering)
            self.sample = sample
            self.history.append(sample)
            if self.recorder.active:
                try:
                    self.recorder.write(sample, self.steering_range.current(self.game))
                except OSError as exc:
                    self.recording_error(exc)
        elif self.sample and (now - self.sample.timestamp > .5 or self.reader.status != "LIVE"):
            self.sample = None
        while self.history and now - self.history[0].timestamp > self.settings["history"]:
            self.history.popleft()
        driving = (self.reader.status == "LIVE" and self.sample is not None
                   and self.sample.status == "LIVE" and now - self.sample.timestamp <= .5)
        self.flag_banner.update(getattr(self.reader, "flag", None), getattr(self.reader, "flag_time", None),
                                self.reader.status, driving or self.demo, now)
        if self.settings["auto_capture"] and not self.capture_failed:
            try:
                self.capture.observe(self.reader.status, sample, getattr(self.reader, "session_info", None),
                                     now, getattr(self.reader, "flag", None))
            except sqlite3.Error as exc:
                self.analysis_error = f"Session recording stopped: {exc}"
                self.capture_failed = True
        self.session_events()
        if self.settings["auto_capture"] and self.capture.lap_event:
            self.pending_lap_event = self.capture.lap_event
        if driving and not self.was_driving and self.report_window:
            self.report_window.hide()
        if (driving or self.demo) and sample:
            self.performance.update(sample, self.capture.active, self.pending_lap_event)
            cue = self.coach.process(sample, self.pending_lap_event)
            self.pending_lap_event = None
            spoken = self.engineer.process(sample, cue,
                self.performance.reference if self.performance.current_valid else None,
                getattr(self.reader, "flag", None), self.settings["voice_coaching"] and not self.demo)
            if self.engineer.interrupt:
                self.speech.cancel()
            if spoken:
                self.speech.speak(spoken.text, self.settings["voice_volume"])
        elif self.was_driving and not (driving or self.demo):
            self.coach.pause()
            self.pending_lap_event = None
            self.performance.pause(interrupted=self.reader.status != "PAUSED")
            self.engineer.pause()
            self.speech.cancel()
        self.was_driving = driving or self.demo
        self.sync_visibility(now)
        if (self.pending_report and self.capture.active is None and not driving and not self.demo
                and (not self.isVisible() or not self.settings["auto_hide"])):
            sid, self.pending_report = self.pending_report, None
            report = self.session_store.report(sid)
            if (self.settings["auto_report"] and report and report["active_seconds"] >= 3
                    and report["sample_count"] >= 10):
                self.open_report(sid=sid)
        self.update()

    def set_auto_hide(self, enabled):
        self.settings["auto_hide"] = enabled
        self.preview_until = 0.0
        self.persist()
        self.sync_visibility(time.monotonic())

    def sync_visibility(self, now):
        driving = (self.reader.status == "LIVE" and self.sample is not None
                   and self.sample.status == "LIVE" and now - self.sample.timestamp <= .5)
        if driving:
            self.preview_until = 0.0
        interacting = self.isVisible() and (self.drag_offset is not None or self.menu.isVisible()
                                             or QApplication.activeModalWidget() is not None)
        visible = (self.demo or not self.settings["auto_hide"] or driving
                   or self.flag_banner.notice_active(now) or now < self.preview_until or interacting)
        if visible and not self.isVisible():
            self.show()
        elif not visible and self.isVisible():
            self.hide()

    def recording_error(self, exc):
        try:
            self.recorder.stop()
        except OSError:
            pass
        self.record_action.setChecked(False)
        self.error = f"Recording stopped: {exc.strerror or exc}"
        self.tray.showMessage("Recording error", self.error,
                              QSystemTrayIcon.MessageIcon.Warning)

    def toggle_record(self):
        try:
            if self.recorder.active:
                self.recorder.stop()
                self.tray.showMessage(
                    "Recording saved", str(self.recorder.path))
            else:
                self.recorder.start(ROOT / "recordings", self.demo, self.game)
                self.error = ""
        except OSError as exc:
            self.recording_error(exc)
        self.record_action.setChecked(self.recorder.active)
        self.update()

    def toggle_lock(self):
        if not self.locked and "L" in self.hotkeys.failed and not self.tray.isVisible():
            self.error = "Lock unavailable: unlock hotkey and system tray are unavailable"
            return
        self.locked = not self.locked
        self.lock_action.setChecked(self.locked)
        self.setCursor(
            Qt.CursorShape.ArrowCursor if self.locked else Qt.CursorShape.SizeAllCursor)
        if QApplication.platformName() == "windows":
            set_click_through(int(self.winId()), self.locked)
        self.setToolTip("Ctrl+Alt+L to unlock" if self.locked else
                        "Drag to move · Right-click for settings · Ctrl+Alt+L to lock")
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.locked and QApplication.platformName() == "windows":
            set_click_through(int(self.winId()), True)
        self.window_stack.refresh()

    def reveal(self):
        self.preview_until = time.monotonic() + 15
        self.show()
        if self.locked:
            self.toggle_lock()
        self.raise_()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.reveal()

    def open_recordings(self):
        directory = ROOT / "recordings"
        try:
            directory.mkdir(exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
        except OSError as exc:
            self.error = str(exc)

    def help(self):
        QMessageBox.information(self, "Telemetry controls",
                                "Drag anywhere to move. Right-click for settings.\n"
                                "Ctrl + mouse wheel: resize.\n\n"
                                "Ctrl+Alt+L — lock / unlock and click through\n"
                                "Ctrl+Alt+R — start / stop CSV recording\n"
                                "Ctrl+Alt+Q — quit\n\n"
                                "Use borderless or windowed mode. The app detects your running game automatically.\n"
                                "See Game telemetry setup for required in-game settings.\n"
                                "The tray icon also provides controls while locked.\n\n"
                                "The overlay hides outside live driving and after a reported race finish.\n"
                                "Use the tray's Show overlay for a 15-second setup preview, or disable Only show while driving.\n\n"
                                "Steering range follows MOZA Pit House automatically while a game is detected.\n"
                                "Keep Pit House running. Per-game fallback rotation is used if it cannot reply.\n"
                                "The active range and source are shown in the right-click menu. Degrees are estimated.\n"
                                "FFB is a game output signal, not wheel torque in Nm. N/A means unavailable.\n"
                                "CSV captures new physics packets at up to about 60 samples/s; only while live.\n"
                                "Demo recordings are labeled separately.")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.locked:
            self.drag_offset = event.globalPosition().toPoint() - self.pos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and not self.locked:
            self.move(event.globalPosition().toPoint() - self.drag_offset)

    def mouseReleaseEvent(self, event):
        if self.drag_offset is not None:
            self.drag_offset = None
            self.persist()

    def moveEvent(self, event):
        super().moveEvent(event)
        if not self.restoring_position and not self.closing:
            # Save moves from dragging and from Windows without writing on
            # every mouse event. Releasing the drag still saves immediately.
            self.position_timer.start()

    def contextMenuEvent(self, event):
        if not self.locked:
            self.menu.popup(event.globalPos())

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and not self.locked:
            scale = round(
                clamp(self.settings["scale"] + event.angleDelta().y() / 1200, .6, 2.5), 2)
            self.change_setting("scale", scale)
            event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        height = self.logical_height()
        p.scale(self.width() / WIDTH, self.height() / height)
        opacity = self.settings["opacity"]
        bg = QLinearGradient(0, 0, WIDTH, height)
        bg.setColorAt(0, QColor(29, 36, 45, int(opacity * 255)))
        bg.setColorAt(1, QColor(10, 15, 22, int(opacity * 255)))
        p.setBrush(bg)
        p.setPen(QPen(QColor(128, 149, 169, 65), 1))
        p.drawRoundedRect(QRectF(.5, .5, WIDTH - 1, height - 1), 12, 12)
        p.save()
        p.translate(23, height / 2)
        p.rotate(-90)
        label(p, -height / 2, -9, height, 18, "TELEMETRY", WHITE, 12, True,
              Qt.AlignmentFlag.AlignCenter)
        p.restore()
        self.draw_graph(p)
        self.draw_bars(p)
        self.draw_wheel(p)
        self.draw_flag(p)
        if self.error:
            label(p, 44, 118, 500, 12, self.error, RED, 9)
        else:
            if self.demo:
                label(p, 44, 118, 80, 12, "DEMO", AMBER, 9, True)
        if self.recorder.active and not self.error:
            if int(time.monotonic() * 2) % 2:
                p.setBrush(RED)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(160, 124), 3, 3)
            elapsed = int(time.monotonic() - self.recorder.started)
            label(p, 170, 118, 128, 12,
                  f"REC  {elapsed // 60:02}:{elapsed % 60:02}", RED, 10, True)
        row_y = HEIGHT
        if self.settings["performance"]:
            p.setPen(QPen(QColor(128, 149, 169, 40), 1))
            p.drawLine(QPointF(44, row_y), QPointF(657, row_y))
            delta = self.performance.delta
            delta_color = MUTED if delta is None else GREEN if delta < -.0005 else RED if delta > .0005 else WHITE
            label(p, 44, row_y + 4, 385, 15, self.performance.timing_text(), delta_color, 12)
            reference = self.performance.reference_text() if self.performance.reference else "Reference unavailable"
            label(p, 430, row_y + 4, 227, 15, reference, MUTED, 10, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row_y += 24
        if self.settings["coaching"]:
            p.setPen(QPen(QColor(128, 149, 169, 40), 1))
            p.drawLine(QPointF(44, row_y), QPointF(657, row_y))
            label(p, 44, row_y + 4, 440, 15, self.coach.text(time.monotonic()), GREEN, 10)
            voice_status = "Voice unavailable" if self.speech.error else self.engineer.status
            label(p, 488, row_y + 4, 169, 15, voice_status, MUTED, 9,
                  align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        p.end()

    def draw_flag(self, p):
        flag = self.flag_banner.flag
        if flag is None:
            return
        # Match the reference: a thin strip above both the graph and input bars.
        rect = QRectF(44, 7, 450, 10)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, 2, 2)
        p.setClipPath(clip)
        if flag == "checkered":
            p.fillRect(rect, QColor("#f4f6f8"))
            cell = rect.height() / 2
            for row in range(2):
                for column in range(math.ceil(rect.width() / cell)):
                    if (row + column) % 2 == 0:
                        p.fillRect(QRectF(rect.x() + column * cell, rect.y() + row * cell, cell, cell),
                                   QColor("#10151c"))
        else:
            color = {"red": RED, "blue": QColor("#459fff"),
                     "yellow": QColor("#ffdb3d"), "green": GREEN}[flag]
            fill = QLinearGradient(0, rect.top(), 0, rect.bottom())
            fill.setColorAt(0, color)
            fill.setColorAt(1, color.darker(165))
            p.fillRect(rect, fill)
        p.restore()

    def draw_graph(self, p):
        x, y, w, h = 44, GRAPH_TOP, 350, GRAPH_HEIGHT
        p.fillRect(QRectF(x, y, w, h), QColor(4, 8, 12, 62))
        for i in range(5):
            p.setPen(QPen(QColor(150, 167, 184, 36), 1))
            yy = y + i * h / 4
            p.drawLine(QPointF(x, yy), QPointF(x + w, yy))
        for i in range(1, 8):
            p.setPen(QPen(QColor(150, 167, 184, 14), 1))
            xx = x + i * w / 8
            p.drawLine(QPointF(xx, y), QPointF(xx, y + h))
        now = time.monotonic()
        seconds = self.settings["history"]
        p.save()
        # Trace paths must not inherit the panel's background fill brush.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setClipRect(QRectF(x - 1, y - 2, w + 2, h + 4))
        for key, color in [("throttle", GREEN), ("brake", RED)]:
            path = QPainterPath()
            previous = None
            for sample in self.history:
                xx = x + w * (1 - (now - sample.timestamp) / seconds)
                value = abs(getattr(sample, key))
                yy = y + h * (1 - value)
                if previous is None or sample.timestamp - previous > .15:
                    path.moveTo(xx, yy)
                else:
                    path.lineTo(xx, yy)
                previous = sample.timestamp
            glow = QColor(color)
            glow.setAlpha(32)
            p.setPen(QPen(glow, 5, Qt.PenStyle.SolidLine,
                     Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
            p.setPen(QPen(color, 1.8, Qt.PenStyle.SolidLine,
                     Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
        p.restore()
        if self.sample is None:
            text = self.reader.status
            p.fillRect(QRectF(x + 10, y + 30, w - 20, 34),
                       QColor(13, 19, 26, 210))
            label(p, x, y + 30, w, 34, text, WHITE, 10,
                  False, Qt.AlignmentFlag.AlignCenter)

    def draw_bars(self, p):
        for i, (key, color) in enumerate([("brake", RED), ("throttle", GREEN), ("ffb", AMBER)]):
            x, y, w, h = 416 + i * 29, GRAPH_TOP, 19, GRAPH_HEIGHT
            raw = getattr(self.sample, key) if self.sample else 0
            available = raw is not None
            value = abs(raw) if available else 0
            p.fillRect(QRectF(x, y, w, h), QColor(5, 10, 16, 115))
            p.setPen(QPen(QColor(148, 164, 180, 25), 1))
            p.drawRect(QRectF(x, y, w, h))
            if self.sample and available:
                gradient = QLinearGradient(0, y, 0, y + h)
                gradient.setColorAt(0, color.lighter(115))
                gradient.setColorAt(1, color.darker(130))
                p.fillRect(QRectF(x + 2, y + h * (1 - value),
                           w - 4, h * value), gradient)
            for j in range(1, 4):
                p.setPen(QPen(QColor(6, 10, 15, 95), 1))
                p.drawLine(QPointF(x, y + j * h / 4),
                           QPointF(x + w, y + j * h / 4))
            if self.sample and not available:
                label(p, x - 2, y + h / 2 - 10, w + 4, 20, "N/A", MUTED, 8,
                      align=Qt.AlignmentFlag.AlignCenter)

    def draw_wheel(self, p):
        cx, cy, r = 593, 65, 46
        angle = self.sample.degrees(
            self.steering_range.current(self.game)) if self.sample else 0
        p.setPen(QPen(QColor(125, 143, 160, 30), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r + 8, r + 8)
        for deg in range(-120, 121, 30):
            rad = math.radians(deg - 90)
            p.setPen(QPen(QColor(136, 155, 172, 75), 1))
            p.drawLine(QPointF(cx + math.cos(rad) * 52, cy + math.sin(rad) * 52),
                       QPointF(cx + math.cos(rad) * 56, cy + math.sin(rad) * 56))
        p.save()
        p.translate(cx, cy)
        p.rotate(angle)
        p.setPen(QPen(QColor("#060b12"), 13))
        p.drawEllipse(QPointF(0, 0), r - 5, r - 5)
        p.setPen(QPen(QColor("#3a4654"), 2))
        p.drawEllipse(QPointF(0, 0), r - 9, r - 9)
        p.setPen(QPen(QColor("#293440"), 11,
                 Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for x, y in [(-35, -3), (35, -3), (0, 36)]:
            p.drawLine(QPointF(0, 5), QPointF(x, y))
        p.setPen(QPen(WHITE, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(0, -44), QPointF(0, -36))
        p.setPen(QPen(QColor("#485463"), 1))
        p.setBrush(QColor("#151d28"))
        p.drawEllipse(QPointF(0, 0), 13, 13)
        p.restore()
        label(p, 529, 116, 128, 14, f"{angle:+.0f}°" if self.sample else "—", WHITE, 12, True,
              Qt.AlignmentFlag.AlignCenter)

    def closeEvent(self, event):
        if self.closing:
            event.accept()
            return
        self.closing = True
        self.timer.stop()
        self.window_stack.close()
        self.hotkeys.close()
        self.reader.close()
        self.steering_range.close()
        self.finish_capture("Application closed")
        self.speech.close()
        if self.report_window:
            self.report_window.hide()
        try:
            self.session_store.close()
        except sqlite3.Error as exc:
            print(f"Session close failed: {exc}", file=sys.stderr)
        try:
            self.recorder.stop()
        except OSError as exc:
            print(f"CSV close failed: {exc}", file=sys.stderr)
        self.persist()
        self.tray.hide()
        event.accept()
        QApplication.instance().quit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true",
                        help="Use synthetic inputs; no game required")
    parser.add_argument("--game", choices=["auto", *GAME_NAMES], default="auto",
                        help="Game source (default: auto-detect the running game)")
    parser.add_argument("--screenshot", type=Path,
                        help="Save a preview image and exit (use with --demo)")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Racing Telemetry Overlay")
    app.setQuitOnLastWindowClosed(False)
    instance_lock = QLockFile(str(ROOT / ".overlay.lock"))
    if not instance_lock.tryLock(0):
        message = ("The telemetry app is already running. Use its system tray icon to open controls or reports."
                   if instance_lock.error() == QLockFile.LockError.LockFailedError else
                   "The app cannot create its startup lock. Check that the project folder is writable.")
        QMessageBox.information(None, "Racing Telemetry", message)
        return 0
    window = Overlay(demo=args.demo, game=args.game)
    if args.screenshot:
        window.preview_until = time.monotonic() + 15
    window.sync_visibility(time.monotonic())
    if args.screenshot:
        def screenshot():
            now = time.monotonic()
            if args.demo:
                window.reader.start = now - window.settings["history"]
                for index in range(window.settings["history"] * 60):
                    sample = window.reader.poll(
                        now - window.settings["history"] + index / 60)
                    window.history.append(sample)
                window.tick()
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(args.screenshot))
            window.close()
        QTimer.singleShot(250, screenshot)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
