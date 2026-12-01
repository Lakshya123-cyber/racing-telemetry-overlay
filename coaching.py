"""Conservative, rate-limited coaching from measured input patterns."""
from collections import deque
from dataclasses import dataclass

from analysis import lap_text


@dataclass(frozen=True)
class Cue:
    text: str
    category: str
    expires: float


class LiveCoach:
    def __init__(self, interval=20):
        self.interval = interval
        self.reset()

    def reset(self):
        self.history = deque()
        self.releases = deque()
        self.last_issued = float("-inf")
        self.categories = {}
        self.started = None
        self.cue = None
        self.best_time = None

    def pause(self):
        self.history.clear()
        self.releases.clear()
        self.cue = None

    def _continuous(self, predicate):
        if not self.history:
            return 0
        earliest = self.history[-1].timestamp
        for sample in reversed(self.history):
            if not predicate(sample):
                break
            earliest = sample.timestamp
        return self.history[-1].timestamp - earliest

    def process(self, sample, lap_event=None):
        now = sample.timestamp
        if self.started is None:
            self.started = now
        previous = self.history[-1] if self.history else None
        if previous and now - previous.timestamp > .5:
            self.pause()
            previous = None
        self.history.append(sample)
        while self.history and now - self.history[0].timestamp > 6:
            self.history.popleft()
        if (previous and 0 < now - previous.timestamp <= .12 and previous.brake - sample.brake > .5
                and abs(sample.steering) > .15 and sample.speed > 50):
            self.releases.append(now)
        while self.releases and now - self.releases[0] > 15:
            self.releases.popleft()
        lap_cue = None
        if lap_event and lap_event["full"] and lap_event["valid"] is True and lap_event["time"]:
            time = lap_event["time"]
            if self.best_time is not None and time < self.best_time:
                lap_cue = ("lap", f"New session best. {self.best_time - time:.1f} seconds quicker.")
            elif self.best_time is None:
                lap_cue = ("lap", f"Clean lap: {lap_text(time)}. Reference established.")
            self.best_time = min(self.best_time, time) if self.best_time is not None else time
        candidates = []
        if self._continuous(lambda s: s.ffb is not None and abs(s.ffb) >= .98 and s.speed > 30) >= 1:
            candidates.append(("ffb", "FFB signal is at its limit. Review the gain."))
        if self._continuous(lambda s: s.throttle > .15 and s.brake > .15 and s.speed > 30) >= .7:
            candidates.append(("overlap", "Check your throttle and brake overlap."))
        if len(self.releases) >= 3:
            candidates.append(("release", "Brake release was abrupt. Try a smoother release."))
        if self._continuous(lambda s: s.throttle < .03 and s.brake < .03 and s.speed > 80 and abs(s.steering) < .12) >= 2:
            candidates.append(("coast", "Long coast detected. Review your lift point."))
        if lap_cue:
            candidates.append(lap_cue)
        if now - self.started < 5 or now - self.last_issued < self.interval:
            return None
        for category, text in candidates:
            if now - self.categories.get(category, float("-inf")) < 60:
                continue
            self.last_issued = self.categories[category] = now
            self.cue = Cue(text, category, now + 8)
            return self.cue
        return None

    def text(self, now):
        return self.cue.text if self.cue and now < self.cue.expires else "Coach ready · gathering driving data"
