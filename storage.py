"""Local settings and a buffered, explicitly started CSV recording."""
from __future__ import annotations

import csv
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from telemetry import Sample

ROOT = Path(__file__).resolve().parent
DEFAULTS = {"x": 80, "y": 80, "scale": 1.0, "history": 8,
            "rotation": 900, "opacity": 0.88, "invert_steering": False,
            "game": "acc", "udp_port": 20777, "moza_sync": True, "auto_hide": True,
            "rotation_by_game": {}, "auto_capture": True, "auto_report": True,
            "coaching": True, "voice_coaching": True, "voice_volume": 45,
            "coach_interval": 20, "performance": True, "reference_mode": "personal_best"}


def load_settings(path: Path = ROOT / "settings.json") -> dict:
    settings = copy.deepcopy(DEFAULTS)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return settings
        for name, low, high, cast in (("x", -30000, 30000, int), ("y", -30000, 30000, int),
                                     ("scale", 0.6, 2.5, float), ("history", 3, 30, int),
                                     ("rotation", 90, 2520, int), ("opacity", 0.2, 1, float),
                                     ("udp_port", 1024, 65535, int),
                                     ("voice_volume", 0, 100, int), ("coach_interval", 10, 120, int)):
            try:
                value = cast(raw[name])
                if low <= value <= high:
                    settings[name] = value
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
        for name in ("invert_steering", "moza_sync", "auto_hide", "auto_capture",
                     "auto_report", "coaching", "voice_coaching", "performance"):
            if isinstance(raw.get(name), bool):
                settings[name] = raw[name]
        if raw.get("reference_mode") in ("personal_best", "session_best", "previous_valid"):
            settings["reference_mode"] = raw["reference_mode"]
        if raw.get("game") in ("acc", "f125", "ams2", "lmu"):
            settings["game"] = raw["game"]
        ranges = raw.get("rotation_by_game")
        if isinstance(ranges, dict):
            for game in ("acc", "f125", "ams2", "lmu"):
                value = ranges.get(game)
                if type(value) is int and 90 <= value <= 2520:
                    settings["rotation_by_game"][game] = value
    except (OSError, ValueError, TypeError):
        pass
    return settings


def save_settings(settings: dict, path: Path = ROOT / "settings.json"):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    temporary.replace(path)


class Recorder:
    def __init__(self):
        self.file = None
        self.path = None
        self.started = 0.0
        self.last_flush = 0.0
        self.rows = 0

    @property
    def active(self):
        return self.file is not None

    def start(self, directory: Path, demo: bool = False, game: str = "acc"):
        directory.mkdir(parents=True, exist_ok=True)
        prefix = f"demo_{game}" if demo else game
        self.path = directory / f"{prefix}_{datetime.now():%Y-%m-%d_%H-%M-%S_%f}.csv"
        self.file = self.path.open("x", newline="", encoding="utf-8")
        self.writer = csv.writer(self.file)
        self.writer.writerow(["utc", "elapsed_s", "packet_id", "source", "game", "throttle",
                              "brake", "ffb_signed", "steering_normalized",
                              "steering_degrees_estimated", "rotation_setting_degrees", "speed_kmh"])
        self.started = time.monotonic()
        self.last_flush = self.started
        self.rows = 0

    def write(self, sample: Sample, rotation: int):
        if not self.file:
            return
        self.writer.writerow([datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                              f"{sample.timestamp - self.started:.4f}", sample.packet_id,
                              sample.status, sample.game, f"{sample.throttle:.5f}", f"{sample.brake:.5f}",
                              "" if sample.ffb is None else f"{sample.ffb:.5f}",
                              f"{sample.steering:.5f}", f"{sample.degrees(rotation):.2f}",
                              rotation, f"{sample.speed:.2f}"])
        self.rows += 1
        if sample.timestamp - self.last_flush >= 1:
            self.file.flush()
            self.last_flush = sample.timestamp

    def stop(self):
        if self.file:
            try:
                self.file.close()
            finally:
                self.file = None
