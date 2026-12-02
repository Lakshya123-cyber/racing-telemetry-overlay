"""Local session capture and telemetry-derived lap analysis. No external service."""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import sqlite3
import statistics
import uuid

from telemetry import Sample, SessionInfo

ACC_POINT_COLUMNS = {"sector": "INTEGER", "sector_last": "REAL", "fuel": "REAL",
    "fuel_per_lap": "REAL", "fuel_laps": "REAL", "session_type": "INTEGER",
    "race_position": "INTEGER", "in_pit": "INTEGER", "nearest_car": "REAL",
    "gap_ahead": "REAL", "gap_behind": "REAL", "mandatory_pits": "INTEGER", "caution": "INTEGER"}
POINT_INSERT = ("INSERT INTO points(session_id,lap,elapsed,lap_time,distance,throttle,brake,steering,speed,ffb,"
    + ",".join(ACC_POINT_COLUMNS) + ") VALUES(" + ",".join("?" for _ in range(10 + len(ACC_POINT_COLUMNS))) + ")")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def lap_text(seconds):
    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        return "—"
    milliseconds = round(seconds * 1000)
    minutes, remainder = divmod(milliseconds, 60000)
    return f"{minutes}:{remainder / 1000:06.3f}"


class SessionStore:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=1)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, started TEXT NOT NULL, ended TEXT,
                game TEXT NOT NULL, demo INTEGER NOT NULL, track TEXT, car TEXT,
                track_length REAL, active_seconds REAL DEFAULT 0,
                complete INTEGER DEFAULT 0, reason TEXT);
            CREATE TABLE IF NOT EXISTS laps (
                session_id TEXT NOT NULL, number INTEGER NOT NULL,
                lap_time REAL, valid INTEGER, full INTEGER NOT NULL, complete INTEGER NOT NULL,
                PRIMARY KEY(session_id, number));
            CREATE TABLE IF NOT EXISTS points (
                id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, lap INTEGER,
                elapsed REAL NOT NULL, lap_time REAL, distance REAL,
                throttle REAL, brake REAL, steering REAL, speed REAL, ffb REAL);
            CREATE INDEX IF NOT EXISTS points_session_lap ON points(session_id,lap);
            CREATE INDEX IF NOT EXISTS session_identity ON sessions(game,demo,track,car);
            PRAGMA user_version=1;
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(points)")}
        for name, kind in ACC_POINT_COLUMNS.items():
            if name not in columns:
                self.db.execute(f"ALTER TABLE points ADD COLUMN {name} {kind}")
        self.db.execute("PRAGMA user_version=2")
        self.db.execute("UPDATE sessions SET complete=1, ended=?, reason='Application interrupted' WHERE complete=0",
                        (utc_now(),))
        self.db.commit()

    def create(self, game, demo, info):
        sid = uuid.uuid4().hex
        self.db.execute("INSERT INTO sessions(id,started,game,demo,track,car,track_length) VALUES(?,?,?,?,?,?,?)",
                        (sid, utc_now(), game, int(demo), info.track, info.car, info.track_length))
        return sid

    def update(self, sid, **fields):
        allowed = {"track", "car", "track_length", "active_seconds", "ended", "complete", "reason"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if fields:
            self.db.execute("UPDATE sessions SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
                            (*fields.values(), sid))

    def add_point(self, sid, sample, elapsed):
        info = sample.session or SessionInfo()
        self.db.execute(POINT_INSERT,
                        (sid, info.lap, elapsed, info.lap_time, info.distance, sample.throttle,
                         sample.brake, sample.steering, sample.speed, sample.ffb,
                         *(getattr(info, name) for name in ACC_POINT_COLUMNS)))

    def save_lap(self, sid, number, lap_time, valid, full, complete):
        self.db.execute("INSERT OR REPLACE INTO laps VALUES(?,?,?,?,?,?)",
                        (sid, number, lap_time, None if valid is None else int(valid), int(full), int(complete)))

    def rewind(self, sid, lap):
        self.db.execute("DELETE FROM points WHERE session_id=? AND lap>=?", (sid, lap))
        self.db.execute("DELETE FROM laps WHERE session_id=? AND number>=?", (sid, lap))

    def sessions(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM sessions ORDER BY rowid DESC LIMIT 200")]

    def points(self, sid, lap=None):
        if lap is None:
            rows = self.db.execute("SELECT * FROM points WHERE session_id=? ORDER BY id", (sid,))
        else:
            rows = self.db.execute("SELECT * FROM points WHERE session_id=? AND lap=? ORDER BY id", (sid, lap))
        return [dict(row) for row in rows]

    def reference_candidates(self, sid, mode="personal_best", before_lap=None):
        session = self.db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if session is None or not session["track"] or not session["car"]:
            return []
        # A formula category cannot identify a particular F1 car across sessions.
        session_only = mode != "personal_best" or (session["game"] == "f125" and session["car"] in ("F1", "F2"))
        condition = " AND s.id=?" if session_only else " AND (s.complete=1 OR s.id=?)"
        params = [session["game"], session["demo"], session["track"], session["car"], sid]
        if mode == "previous_valid" and before_lap is not None:
            condition += " AND l.number<?"
            params.append(before_lap)
        order = "l.number DESC" if mode == "previous_valid" else "l.lap_time ASC"
        return self.db.execute("""SELECT l.*,s.track_length,s.game,s.track,s.car,s.demo,s.started
            FROM laps l JOIN sessions s ON s.id=l.session_id
            WHERE s.game=? AND s.demo=? AND s.track=? AND s.car=?
            AND l.valid=1 AND l.full=1 AND l.complete=1 AND l.lap_time>0""" + condition + " ORDER BY " + order,
            params)

    def report(self, sid):
        row = self.db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            return None
        report = dict(row)
        report["laps"] = [dict(lap) for lap in self.db.execute("SELECT * FROM laps WHERE session_id=? ORDER BY number", (sid,))]
        points = self.points(sid)
        report["sample_count"] = len(points)
        complete = [lap for lap in report["laps"] if lap["full"] and lap["complete"]]
        valid = [lap for lap in complete if lap["valid"] == 1]
        timed = [lap for lap in valid if lap["lap_time"] is not None and lap["lap_time"] > 0]
        report["complete_laps"] = len(complete)
        report["valid_laps"] = len(valid)
        # Game validity and completeness of our input capture are separate facts.
        observed = [lap for lap in report["laps"] if lap["complete"]]
        report["completed_laps"] = len(observed)
        report["game_valid_laps"] = sum(lap["valid"] == 1 for lap in observed)
        report["best_lap"] = min(timed, key=lambda lap: lap["lap_time"]) if timed else None
        times = [lap["lap_time"] for lap in timed]
        report["consistency"] = max(0, 100 * (1 - statistics.pstdev(times) / statistics.mean(times))) if len(times) >= 3 else None
        moving = [p for p in points if p["speed"] > 30]
        ffb = [p for p in points if p["ffb"] is not None]
        report["overlap_percent"] = 100 * sum(p["throttle"] > .15 and p["brake"] > .15 for p in moving) / len(moving) if moving else None
        report["ffb_limit_percent"] = 100 * sum(abs(p["ffb"]) >= .98 for p in ffb) / len(ffb) if ffb else None
        report["insights"] = session_insights(report)
        return report

    def commit(self):
        self.db.commit()

    def close(self):
        self.db.commit()
        self.db.close()


class SessionCapture:
    """20 Hz automatic capture; pauses stay in-session, garage returns finish it."""
    def __init__(self, store):
        self.store = store
        self.active = None
        self.events = []
        self.latest = None
        self.lap_event = None
        self.info = SessionInfo()

    def _begin(self, sample):
        self.info = sample.session or SessionInfo()
        self.saved_metadata = {key: getattr(self.info, key) for key in ("track", "car", "track_length")}
        self.active = self.store.create(sample.game, sample.status == "DEMO", self.info)
        self.game = sample.game
        self.started = self.last_sample = sample.timestamp
        self.last_point = float("-inf")
        self.last_flush = sample.timestamp
        self.active_seconds = 0.0
        self.stop_since = None
        self.last_status = sample.status
        self.current_lap = self.info.lap
        self.full = (self.info.lap_time is not None and self.info.lap_time <= .25
                     and (self.info.distance is None or self.info.distance <= .003))
        self.valid = self.info.lap_valid
        self.lap_points = 0
        self.last_lap_clock = self.info.lap_time
        self.events.append(("started", self.active))

    def _identity_changed(self, sample):
        info = sample.session or SessionInfo()
        return (sample.game != self.game or any(a and b and a != b for a, b in (
            (self.info.uid, info.uid), (self.info.track, info.track), (self.info.car, info.car))))

    def _lap_metadata(self, info, allow_rewind=True):
        if info.lap is not None:
            rewound = (self.current_lap is not None and (info.lap < self.current_lap or
                       (info.lap == self.current_lap and info.lap_time is not None and self.last_lap_clock is not None
                        and info.lap_time < self.last_lap_clock - 1)))
            if rewound:
                if not allow_rewind:
                    return
                self.store.rewind(self.active, info.lap)
                self.current_lap, self.full, self.lap_points = info.lap, False, 0
                self.valid = info.lap_valid
            elif self.current_lap is not None and info.lap > self.current_lap:
                if self.lap_points:
                    # The game's last-lap clock belongs to the previous lap only
                    # when the counter advanced exactly once.
                    lap_time = info.last_lap_time if info.lap == self.current_lap + 1 else None
                    self.store.save_lap(self.active, self.current_lap, lap_time, self.valid, self.full, True)
                    self.lap_event = {"number": self.current_lap, "time": lap_time,
                                      "valid": self.valid, "full": self.full}
                self.current_lap, self.lap_points = info.lap, 0
                self.full = (info.lap_time is not None and info.lap_time <= .5
                             and (info.distance is None or info.distance <= .01))
                self.valid = info.lap_valid
            elif self.current_lap is None:
                self.current_lap, self.full = info.lap, False
            if info.lap_valid is False:
                self.valid = False
            elif self.valid is None:
                self.valid = info.lap_valid
            self.last_lap_clock = info.lap_time
        self.info = info
        metadata = {key: getattr(info, key) for key in ("track", "car", "track_length")
                    if getattr(info, key) is not None and getattr(info, key) != self.saved_metadata.get(key)}
        if metadata:
            self.store.update(self.active, **metadata)
            self.saved_metadata.update(metadata)

    def observe(self, status, sample, info, now, flag=None):
        self.lap_event = None
        if sample is not None and status in ("LIVE", "DEMO"):
            if self.active and self._identity_changed(sample):
                self.finish("Track, car, or session changed", now)
            if not self.active:
                self._begin(sample)
            info = sample.session or SessionInfo()
            dt = sample.timestamp - self.last_sample
            if dt > .5 and self.last_status in ("LIVE", "DEMO"):
                self.full = False
            self._lap_metadata(info)
            if 0 < dt <= .5 and self.last_status in ("LIVE", "DEMO"):
                self.active_seconds += dt
            self.last_sample = sample.timestamp
            self.last_status = status
            self.stop_since = None
            if sample.timestamp - self.last_point >= .05 - 1e-6:
                self.store.add_point(self.active, sample, sample.timestamp - self.started)
                self.last_point = sample.timestamp
                self.lap_points += 1
            if now - self.last_flush >= 1:
                self.store.update(self.active, active_seconds=self.active_seconds)
                self.store.commit()
                self.last_flush = now
            return
        if not self.active:
            return
        if info is not None and not any(a and b and a != b for a, b in (
                (self.info.uid, info.uid), (self.info.track, info.track), (self.info.car, info.car))):
            self._lap_metadata(info, allow_rewind=False)
        if status == "SESSION ENDED" and flag != "red":
            self.finish("Race/session finished", now)
        elif status.startswith("WAITING FOR ") or status in (
                "IN GARAGE", "IN MENUS", "REPLAY", "REPLAY / MONITOR", "SPECTATING", "F1 UDP CONNECTION LOST"):
            if self.stop_since is None:
                self.stop_since = now
            elif now - self.stop_since >= 3:
                self.finish("Returned to garage or session menu", now)
        else:
            self.stop_since = None
            if status == "NO NEW TELEMETRY":
                self.full = False
        self.last_status = status

    def finish(self, reason, now):
        if self.active is None:
            return None
        if self.current_lap is not None and self.lap_points:
            self.store.save_lap(self.active, self.current_lap, None, self.valid, self.full, False)
        sid = self.active
        self.store.update(sid, ended=utc_now(), complete=1, active_seconds=self.active_seconds, reason=reason)
        self.store.commit()
        self.active = None
        self.latest = sid
        self.events.append(("finished", sid))
        return sid


def session_insights(report):
    insights = []
    if report["complete_laps"] == 0:
        insights.append("No complete laps were captured. Partial laps are listed separately and excluded from pace comparisons.")
    if report["consistency"] is None:
        insights.append("Record at least three complete, valid, timed laps to calculate consistency.")
    overlap = report["overlap_percent"]
    if overlap is not None:
        insights.append(f"Throttle and brake both exceeded 15% in {overlap:.1f}% of samples above 30 km/h. Review pedal transitions if this overlap was unintended.")
    clipping = report["ffb_limit_percent"]
    if clipping is not None and clipping > 1:
        insights.append(f"The FFB output reached its normalized limit in {clipping:.1f}% of captured samples. Review game FFB gain; this is not a measurement of wheelbase torque.")
    if report["best_lap"]:
        insights.append(f"Reference lap: Lap {report['best_lap']['number']} at {lap_text(report['best_lap']['lap_time'])}. Compare braking and throttle pickup against this lap.")
    return insights


def _braking_events(points):
    events = []
    braking = False
    for point in points:
        if point["distance"] is None:
            continue
        if point["brake"] >= .2 and not braking:
            events.append(point["distance"])
            braking = True
        elif point["brake"] < .05:
            braking = False
    return events


def comparison_insight(reference, selected, track_length=None):
    ref, chosen = _braking_events(reference), _braking_events(selected)
    differences, used = [], set()
    for position in chosen:
        candidates = [(abs(position - other), index, other) for index, other in enumerate(ref) if index not in used]
        if not candidates:
            continue
        distance, index, other = min(candidates)
        if distance <= .04:
            used.add(index)
            differences.append(position - other)
    if len(differences) < 2:
        return "Not enough matched braking zones for a distance-based comparison."
    difference = statistics.median(differences)
    direction = "later" if difference > 0 else "earlier"
    amount = f"{abs(difference) * track_length:.0f} m" if track_length else f"{abs(difference) * 100:.2f}% of lap distance"
    return (f"Across {len(differences)} matched braking zones, the selected lap began braking a median {amount} {direction} than the reference. "
            "This describes a timing difference, not its effect on lap time.")
