from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest

from acc_engineering import context_text, lap_analysis, learn_zones, sector_times
from analysis import SessionStore
from references import ReferenceLap
from telemetry import Sample, SessionInfo


def curve(delay=0):
    points = []
    for index in range(1800):
        distance = index / 1800
        corner = any(start <= distance < end for start, end in ((.15, .22), (.45, .55), (.8, .87)))
        loss = delay * max(0, min(1, (distance - .15) / .07))
        sector = 1 if distance < 1 / 3 else 2 if distance < 2 / 3 else 3
        points.append({"distance": distance, "lap_time": distance * 90 + loss,
            "elapsed": distance * 90 + loss, "speed": 80 if corner else 180,
            "brake": .8 if corner else 0, "steering": .3 if corner else 0,
            "throttle": 0 if corner else 1, "sector": sector,
            "sector_last": None if sector == 1 else 30 + delay if sector == 2 else 30})
    lap = {"session_id": "test", "number": 1, "lap_time": 90 + delay,
           "track_length": 5000, "valid": 1, "full": 1, "complete": 1}
    return ReferenceLap.build(lap, points), lap, points


def sample(point, now=None, **extra):
    info = SessionInfo(lap=1, lap_time=point["lap_time"], distance=point["distance"],
        lap_valid=True, sector=point["sector"], sector_last=point["sector_last"], **extra)
    return Sample(point["elapsed"] if now is None else now, 1, point["throttle"],
        point["brake"], 0, .3, point["steering"], point["speed"], "LIVE", "acc", info)


class ACCAnalysisTests(unittest.TestCase):
    def test_learned_zones_and_sector_deltas_measure_local_loss(self):
        reference, _, _ = curve()
        _, lap, points = curve(.6)
        detail = lap_analysis(reference, lap, points)
        self.assertEqual(len(detail["zones"]), 3)
        self.assertAlmostEqual(detail["zones"][0]["delta"], .6, places=5)
        self.assertAlmostEqual(detail["zones"][1]["delta"], 0, places=5)
        self.assertAlmostEqual(detail["sectors"][0]["delta"], .6)
        self.assertAlmostEqual(detail["sectors"][1]["delta"], 0)
        self.assertAlmostEqual(detail["sectors"][2]["delta"], 0)
        self.assertGreater(detail["zones"][0]["entry_speed"], detail["zones"][0]["minimum_speed"])

    def test_invalid_partial_or_missing_position_cannot_produce_zone_analysis(self):
        reference, lap, points = curve()
        self.assertIsNone(lap_analysis(reference, {**lap, "valid": 0}, points))
        self.assertIsNone(lap_analysis(reference, {**lap, "full": 0}, points))
        broken = [dict(point) for point in points]
        broken[100]["distance"] = None
        self.assertIsNone(lap_analysis(reference, lap, broken))

    def test_old_recordings_can_compare_zones_without_inventing_sectors(self):
        reference, lap, points = curve()
        for point in points:
            point.pop("sector")
            point.pop("sector_last")
        detail = lap_analysis(reference, lap, points)
        self.assertEqual(len(detail["zones"]), 3)
        self.assertTrue(all(sector["time"] is None and sector["delta"] is None for sector in detail["sectors"]))


    def test_sector_index_before_split_uses_the_settled_game_time(self):
        _, lap, points = curve(.6)
        for point in points:
            if 30.6 <= point["lap_time"] < 30.75:
                point["sector_last"] = 25
        self.assertAlmostEqual(sector_times(points, lap["lap_time"])[1], 30.6)

    def test_traffic_affected_zone_is_excluded_from_comparison(self):
        reference, _, _ = curve()
        _, lap, points = curve(.6)
        for point in points:
            if .15 < point["distance"] < .22:
                point["nearest_car"] = 10
        detail = lap_analysis(reference, lap, points)
        self.assertFalse(any(zone["zone"] == 1 for zone in detail["zones"]))


    def test_context_displays_fuel_range_and_remaining_pit_stops(self):
        summary = context_text(SessionInfo(fuel=10, fuel_per_lap=2, race_position=5, gap_ahead=1.2, mandatory_pits=1))
        self.assertIn("P5", summary)
        self.assertIn("5.0 laps", summary)
        self.assertIn("Pit stops left 1", summary)


    def test_context_columns_survive_database_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "session.sqlite3"
            store = SessionStore(path)
            sid = store.create("acc", False, SessionInfo())
            _, _, points = curve()
            store.add_point(sid, sample(points[0], fuel=15, gap_ahead=2.5, nearest_car=12), 0)
            store.close()
            store = SessionStore(path)
            try:
                point = store.points(sid)[0]
                self.assertEqual((point["fuel"], point["gap_ahead"], point["nearest_car"]), (15, 2.5, 12))
                self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 2)
            finally:
                store.close()

    def test_existing_point_schema_is_upgraded_without_losing_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.sqlite3"
            connection = sqlite3.connect(path)
            connection.execute("CREATE TABLE points(id INTEGER PRIMARY KEY,session_id TEXT,lap INTEGER,elapsed REAL,lap_time REAL,distance REAL,throttle REAL,brake REAL,steering REAL,speed REAL,ffb REAL)")
            connection.execute("INSERT INTO points VALUES(1,'old',1,0,0,0,.8,0,.1,120,.2)")
            connection.commit()
            connection.close()
            store = SessionStore(path)
            try:
                point = store.points("old")[0]
                self.assertEqual(point["throttle"], .8)
                self.assertIsNone(point["sector"])
                self.assertIsNone(point["gap_ahead"])
            finally:
                store.close()
