"""Validated saved references, distance-aligned deltas, and communication windows."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math

from analysis import lap_text

REFERENCE_MODES = {"personal_best": "Personal best", "session_best": "Session best",
                   "previous_valid": "Previous valid lap"}


@dataclass
class ReferenceLap:
    session_id: str
    number: int
    lap_time: float
    track_length: float | None
    points: list
    distances: list
    clocks: list

    def __post_init__(self):
        self.hazards = [index for index, point in enumerate(self.points)
                        if point["brake"] > .05 or abs(point["steering"]) > .12 or point["throttle"] < .5]

    @classmethod
    def build(cls, lap, points):
        if not (lap["full"] and lap["complete"] and lap["valid"] == 1
                and lap["lap_time"] and math.isfinite(lap["lap_time"]) and lap["lap_time"] > 0):
            return None
        if len(points) < 30:
            return None
        distances, clocks = [], []
        for point in points:
            distance, clock = point["distance"], point["lap_time"]
            if (distance is None or clock is None or not math.isfinite(distance) or not math.isfinite(clock)
                    or not 0 <= distance <= 1 or not 0 <= clock <= lap["lap_time"] + .1):
                return None
            if distances:
                if distance < distances[-1] - .0001 or clock < clocks[-1] - .01:
                    return None
                if distance - distances[-1] > .025 or clock - clocks[-1] > .75:
                    return None
            distances.append(distance)
            clocks.append(clock)
        if distances[0] > .003 or clocks[0] > .25 or distances[-1] < .98 or lap["lap_time"] - clocks[-1] > .75:
            return None
        return cls(lap["session_id"], lap["number"], lap["lap_time"], lap["track_length"], points, distances, clocks)

    def time_at(self, distance):
        if distance is None or not math.isfinite(distance) or not 0 <= distance <= 1:
            return None
        index = bisect_right(self.distances, distance)
        if index == 0:
            left_d, left_t, right_d, right_t = 0, 0, self.distances[0], self.clocks[0]
        elif index == len(self.distances):
            left_d, left_t, right_d, right_t = self.distances[-1], self.clocks[-1], 1, self.lap_time
        else:
            left_d, left_t, right_d, right_t = self.distances[index - 1], self.clocks[index - 1], self.distances[index], self.clocks[index]
        return left_t if right_d == left_d else left_t + (distance - left_d) * (right_t - left_t) / (right_d - left_d)

    def communication_window(self, distance, speed):
        """Conservative estimate, shortened at higher speeds; never a track guarantee."""
        clock = self.time_at(distance)
        if clock is None or not math.isfinite(speed) or speed < 60:
            return None
        index = min(bisect_left(self.distances, distance), len(self.points) - 1)
        current = self.points[index]
        if current["brake"] > .05 or abs(current["steering"]) > .12 or current["throttle"] < .5:
            return 0
        if not self.hazards:
            return None
        hazard = bisect_left(self.hazards, index)
        wraps = int(hazard == len(self.hazards))
        point = self.points[self.hazards[hazard % len(self.hazards)]]
        seconds = point["lap_time"] + wraps * self.lap_time - clock
        distance_left = point["distance"] + wraps - distance
        factor = min(1, max(0, current["speed"]) / speed)
        seconds *= factor
        if self.track_length:
            seconds = min(seconds, distance_left * self.track_length / (speed / 3.6))
        return max(0, seconds * .7)


def load_reference(store, sid, mode="personal_best", before_lap=None):
    session = store.db.execute("SELECT track_length FROM sessions WHERE id=?", (sid,)).fetchone()
    if session is None:
        return None
    for row in store.reference_candidates(sid, mode, before_lap):
        lap = dict(row)
        a, b = session["track_length"], lap["track_length"]
        if a and b and abs(a - b) / max(a, b) > .01:
            continue
        reference = ReferenceLap.build(lap, store.points(lap["session_id"], lap["number"]))
        if reference:
            return reference
    return None


class LivePerformance:
    def __init__(self, store, mode="personal_best"):
        self.store, self.mode = store, mode
        self.reset()

    def reset(self):
        self.sid = self.identity = None
        self.reference = None
        self.delta = None
        self.info = None
        self.current_valid = False
        self.last_lap = None
        self.reason = "Complete a clean lap to establish a reference"
        self.previous_clock = self.previous_distance = self.previous_lap = None
        self.previous_timestamp = None
        self.blocked_lap = None
        self.invalid_lap = None

    def pause(self, interrupted=False):
        if interrupted:
            self.blocked_lap = self.previous_lap
        self.delta = None
        self.previous_timestamp = None
        self.identity = None

    def set_mode(self, mode):
        self.mode = mode
        self.identity = None
        self.reference = None
        self.delta = None

    def update(self, sample, sid, lap_event=None, refresh=False):
        info = sample.session
        self.delta, self.info = None, info
        if sid != self.sid:
            self.reset()
            self.sid, self.info = sid, info
            refresh = True
        if info is None or sid is None:
            self.reason = "Automatic capture and lap metadata are needed"
            return
        self.game = sample.game
        identity = (info.track, info.car, info.track_length, self.mode)
        if identity != self.identity or refresh or lap_event:
            self.identity = identity
            self.reference = load_reference(self.store, sid, self.mode)
        if lap_event:
            self.last_lap = lap_event["time"]
        elif info.last_lap_time is not None:
            self.last_lap = info.last_lap_time
        if self.previous_lap is not None:
            clock_back = info.lap_time is not None and self.previous_clock is not None and info.lap_time < self.previous_clock - .25
            distance_back = info.distance is not None and self.previous_distance is not None and info.distance < self.previous_distance - .01
            if info.lap is not None and (info.lap < self.previous_lap or (info.lap == self.previous_lap and (clock_back or distance_back))):
                self.blocked_lap = info.lap
                self.reference = load_reference(self.store, sid, self.mode)
            elif info.lap != self.previous_lap:
                self.blocked_lap = None
                self.invalid_lap = None
        if self.previous_timestamp is not None and sample.timestamp - self.previous_timestamp > .5:
            self.blocked_lap = info.lap
        self.previous_lap, self.previous_clock, self.previous_distance = info.lap, info.lap_time, info.distance
        self.previous_timestamp = sample.timestamp
        if info.lap_valid is False:
            self.invalid_lap = info.lap
        self.current_valid = (info.lap_valid is True and info.lap is not None
                              and info.lap not in (self.blocked_lap, self.invalid_lap))
        if not self.reference:
            self.reason = "No complete distance reference yet"
        elif not self.current_valid:
            self.reason = "Current lap invalid, rewound, or interrupted"
        elif info.lap_time is None or info.distance is None:
            self.reason = "Lap clock or track position unavailable"
        else:
            reference_time = self.reference.time_at(info.distance)
            if reference_time is not None:
                self.delta = info.lap_time - reference_time
                self.reason = ""

    def reference_text(self):
        title = REFERENCE_MODES[self.mode]
        if getattr(self, "game", None) == "f125" and self.info and self.info.car in ("F1", "F2") and self.mode == "personal_best":
            title = "Session best (F1)"
        return (f"{title} · {lap_text(self.reference.lap_time)}"
                if self.reference else self.reason)

    def timing_text(self):
        lap = self.info.lap if self.info else None
        current = self.info.lap_time if self.info else None
        delta = f"{self.delta:+.3f}s" if self.delta is not None else "—"
        current_text = "0:00.000" if current == 0 else lap_text(current)
        return f"L{lap if lap is not None else '—'}  {current_text}    Δ {delta}    LAST {lap_text(self.last_lap)}"
