"""Conservative driving-workload heuristics and bounded voice scheduling."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class WorkloadState:
    level: str
    score: int
    stable: bool


class DriverWorkload:
    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = None
        self.stable_since = None
        self.state = WorkloadState("unknown", 100, False)

    def update(self, sample, flag=None):
        previous, self.previous = self.previous, sample
        values = (sample.timestamp, sample.throttle, sample.brake, sample.steering, sample.speed)
        dt = sample.timestamp - previous.timestamp if previous else None
        if (not all(math.isfinite(value) for value in values) or dt is None or not 0 < dt <= .5
                or sample.session is None or sample.session.in_garage or flag not in (None, "green")):
            self.stable_since = None
            self.state = WorkloadState("unknown", 100, False)
            return self.state
        steering_rate = abs(sample.steering - previous.steering) / dt
        pedal_rate = abs(sample.throttle - previous.throttle) / dt
        acceleration = (sample.speed - previous.speed) / (3.6 * dt)
        high = sample.brake > .08 or abs(sample.steering) > .15 or steering_rate > .5 or acceleration < -3 or sample.speed < 40
        low = (not high and sample.brake <= .03 and abs(sample.steering) <= .1
               and steering_rate <= .3 and sample.throttle >= .5 and pedal_rate <= 1.5
               and -1.5 <= acceleration <= 8 and sample.speed >= 60)
        if low:
            if self.stable_since is None:
                self.stable_since = sample.timestamp
        else:
            self.stable_since = None
        score = 90 if high else 15 if low else 55
        self.state = WorkloadState("high" if high else "low" if low else "moderate", score,
                                   low and sample.timestamp - self.stable_since >= 1)
        return self.state


class VoiceScheduler:
    PRIORITY = {"lap": 4, "ffb": 3, "overlap": 2, "release": 2, "coast": 1}

    def __init__(self, interval=20):
        self.interval = interval
        self.workload = DriverWorkload()
        self.reset()

    def reset(self):
        self.pending = {}
        self.last_spoken = float("-inf")
        self.speaking_until = None
        self.interrupt = False
        self.status = "Waiting for driving data"
        self.workload.reset()

    def pause(self):
        self.pending.clear()
        self.speaking_until = None
        self.workload.reset()
        self.status = "Paused"

    @staticmethod
    def duration(text):
        return len(text.split()) / 2 + 1.25

    def process(self, sample, cue, reference, flag=None, enabled=True):
        now = sample.timestamp
        self.interrupt = False
        state = self.workload.update(sample, flag)
        self.pending = {key: item for key, item in self.pending.items() if now < item[0]}
        if not enabled:
            self.interrupt = self.speaking_until is not None
            self.pause()
            self.status = "Voice muted"
            return None
        if cue and cue.category in self.PRIORITY and now < cue.expires + 12:
            self.pending[cue.category] = (cue.expires + 12, cue)
        info = sample.session
        window = (reference.communication_window(info.distance, sample.speed)
                  if reference and info and info.lap_valid is True else None)
        if self.speaking_until is not None and now >= self.speaking_until:
            self.speaking_until = None
        if self.speaking_until is not None:
            if state.level != "low" or window is None or window < self.speaking_until - now + 2:
                self.interrupt = True
                self.speaking_until = None
                self.status = "Voice paused for driving"
            else:
                self.status = "Speaking"
            return None
        if not state.stable:
            self.status = "Waiting for stable driving"
            return None
        if window is None:
            self.status = "Waiting for a reference"
            return None
        self.status = "Listening"
        if now - self.last_spoken < self.interval or not self.pending:
            return None
        ordered = sorted(self.pending.values(), key=lambda item: (-self.PRIORITY.get(item[1].category, 0), item[0]))
        for _, candidate in ordered:
            duration = self.duration(candidate.text)
            if window >= duration + 2.5:
                self.pending.pop(candidate.category)
                self.last_spoken = now
                self.speaking_until = now + duration
                self.status = "Speaking"
                return candidate
        self.status = "Waiting for a longer straight"
        return None
