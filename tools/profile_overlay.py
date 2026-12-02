"""CPU/render microbenchmark; does not measure simulator FPS or DWM overhead.

Run: python -m tools.profile_overlay --frames 1200 --output artifacts/profile-before
Uses synthetic telemetry, temporary settings/history, and Qt offscreen rendering.
"""
import argparse
import cProfile
from dataclasses import replace
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import pstats
import tempfile
import time
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from app import Overlay
from telemetry import SessionInfo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=1200)
    parser.add_argument("--output", type=Path, default=Path("artifacts/profile"))
    parser.add_argument("--paint-hz", type=int, default=60)
    args = parser.parse_args()
    application = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        overlay = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
        overlay.timer.stop()
        overlay.show()
        application.processEvents()
        origin = time.monotonic()
        overlay.reader.start = origin - 53
        initial = overlay.reader.poll(origin)
        overlay.capture.observe("DEMO", initial, initial.session, origin)
        sid = overlay.capture.active
        # A completed reference in the same session exercises the live delta path.
        for index in range(900):
            info = replace(initial.session, lap=1, lap_time=index / 20, distance=index / 900)
            overlay.session_store.add_point(sid, replace(initial, session=info), index / 20)
        overlay.session_store.save_lap(sid, 1, 45, True, True, True)
        overlay.session_store.commit()
        for index in range(500):
            overlay.history.append(overlay.reader.poll(origin - 8 + index * .016))
        profile = cProfile.Profile()
        now = [origin]
        paints = 0
        next_paint = origin
        before_cpu, before_wall = time.process_time(), time.perf_counter()
        with patch("app.time.monotonic", side_effect=lambda: now[0]):
            profile.enable()
            for index in range(args.frames):
                now[0] = origin + index * .016
                overlay.tick()
                if now[0] >= next_paint:
                    overlay.grab()
                    period = 1 / args.paint_hz
                    next_paint = now[0] + period - ((now[0] - next_paint) % period)
                    paints += 1
            profile.disable()
        result = {"ticks": args.frames, "paints": paints,
                  "cpu_seconds": round(time.process_time() - before_cpu, 4),
                  "wall_seconds": round(time.perf_counter() - before_wall, 4)}
        result["cpu_ms_per_tick"] = round(result["cpu_seconds"] * 1000 / args.frames, 4)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        with args.output.with_suffix(".txt").open("w", encoding="utf-8") as file:
            pstats.Stats(profile, stream=file).strip_dirs().sort_stats("cumulative").print_stats(25)
        print(json.dumps(result))
        overlay.close()


if __name__ == "__main__":
    main()
