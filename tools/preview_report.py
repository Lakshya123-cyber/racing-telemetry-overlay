"""Generate labeled synthetic README previews: python -m tools.preview_report."""
import math
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from dataclasses import replace
import tempfile
import time

from PySide6.QtWidgets import QApplication
from app import Overlay
from analysis import SessionCapture, SessionStore
from coaching import Cue
from reports import ReportWindow
from references import LivePerformance
from telemetry import Sample, SessionInfo


def main():
    application = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        overlay = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
        overlay.timer.stop()
        overlay.settings["opacity"] = 1
        now = time.monotonic()
        for index in range(500):
            sample = overlay.reader.poll(now - 8 + index * .016)
            overlay.history.append(sample)
            overlay.sample = sample
        overlay.coach.cue = Cue("Brake release was abrupt. Try a smoother release.", "release", now + 60)
        overlay.show()
        application.processEvents()
        target = Path(__file__).resolve().parents[1] / "docs" / "images"
        target.mkdir(parents=True, exist_ok=True)
        store = SessionStore(":memory:")
        capture = SessionCapture(store)
        now = 100.0
        durations = (86.392, 87.6, 86.8)
        for lap, duration in enumerate(durations, 1):
            for index in range(math.ceil(duration * 20)):
                clock = index / 20
                distance = min(clock / duration, .99999)
                phase = (distance * 6 + (.12 if lap == 2 else 0)) % 1
                brake = max(0, 1 - abs(phase - .2) / .12)
                throttle = min(1, max(0, (phase - .28) / .15)) if phase > .1 else 1
                info = SessionInfo(lap=lap, lap_time=clock, last_lap_time=durations[lap - 2] if lap > 1 else None,
                                   lap_valid=True, distance=distance, track="Laguna Seca (synthetic demo)",
                                   car="Porsche 992 GT3 R", track_length=3602)
                sample = Sample(now, index, throttle, brake, 0, .35, .1, 150, "DEMO", "acc", info)
                capture.observe("DEMO", sample, None, now)
                now += .05
        info = SessionInfo(lap=4, lap_time=0, last_lap_time=durations[-1], lap_valid=True, distance=0)
        capture.observe("DEMO", Sample(now, 0, 1, 0, 0, .3, 0, 150, "DEMO", "acc", info), None, now)
        capture.finish("Demo session finished", now)
        overlay.performance = LivePerformance(store, overlay.settings["reference_mode"])
        overlay.performance.update(replace(overlay.sample, session=SessionInfo(
            lap=4, lap_time=21.5, last_lap_time=86.8, lap_valid=True, distance=.25,
            track="Laguna Seca (synthetic demo)", car="Porsche 992 GT3 R", track_length=3602)), capture.latest)
        overlay.engineer.status = "Voice muted (demo)"
        overlay.grab().save(str(target / "overlay-preview.png"))
        report = ReportWindow(store, overlay.settings)
        report.resize(1060, 980)
        report.open_session(capture.latest)
        report.lap_selector.setCurrentIndex(1)
        application.processEvents()
        report.grab().save(str(target / "session-report.png"))
        report.hide()
        overlay.close()
        store.close()


if __name__ == "__main__":
    main()
