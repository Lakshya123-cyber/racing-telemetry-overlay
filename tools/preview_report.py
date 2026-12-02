"""Generate labeled synthetic README previews: python -m tools.preview_report."""
import math
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from dataclasses import replace
import tempfile
import time

from PySide6.QtWidgets import QApplication, QScrollArea
from app import Overlay
from analysis import SessionCapture, SessionStore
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
                                   car="Porsche 992 GT3 R", track_length=3602,
                                   sector=1 if distance < 1 / 3 else 2 if distance < 2 / 3 else 3,
                                   sector_last=duration / 3 if distance >= 1 / 3 else None,
                                   fuel=30 - clock / duration * 2.5, fuel_per_lap=2.5,
                                   race_position=5, gap_ahead=1.3, gap_behind=2.1, mandatory_pits=1)
                sample = Sample(now, index, throttle, brake, 0, .35, .1, 180 - brake * 90 + throttle * 20, "DEMO", "acc", info)
                capture.observe("DEMO", sample, None, now)
                now += .05
        info = SessionInfo(lap=4, lap_time=0, last_lap_time=durations[-1], lap_valid=True, distance=0)
        capture.observe("DEMO", Sample(now, 0, 1, 0, 0, .3, 0, 150, "DEMO", "acc", info), None, now)
        capture.finish("Demo session finished", now)
        overlay.performance = LivePerformance(store, overlay.settings["reference_mode"])
        overlay.performance.update(replace(overlay.sample, session=SessionInfo(
            lap=4, lap_time=21.5, last_lap_time=86.8, lap_valid=True, distance=.25,
            track="Laguna Seca (synthetic demo)", car="Porsche 992 GT3 R", track_length=3602)), capture.latest)
        overlay.grab().save(str(target / "overlay-preview.png"))
        report = ReportWindow(store, overlay.settings)
        report.resize(1060, 980)
        report.open_session(capture.latest)
        report.lap_selector.setCurrentIndex(1)
        application.processEvents()
        report.grab().save(str(target / "session-report.png"))
        scroll = report.findChild(QScrollArea)
        scroll.verticalScrollBar().setValue(report.acc_frame.y())
        application.processEvents()
        report.grab().save(str(target / "acc-engineering.png"))
        report.hide()
        overlay.close()
        store.close()


if __name__ == "__main__":
    main()
