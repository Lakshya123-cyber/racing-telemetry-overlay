import csv
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from storage import DEFAULTS, Recorder, load_settings, save_settings
from telemetry import ACCReader, Graphics, Physics, ReadOnlyMapping, Sample, SessionInfo, decode
from analysis import SessionStore, SessionCapture


def packet(number=1, throttle=.8, brake=.4, clutch=.2, steer=-.5, ffb=-.7):
    data = bytearray(368)
    for fmt, offset, value in [("i", 0, number), ("f", 4, throttle), ("f", 8, brake),
                               ("f", 24, steer), ("f", 28, 150), ("f", 308, ffb),
                               ("f", 364, clutch)]:
        struct.pack_into("<" + fmt, data, offset, value)
    return data


def graphics_packet(number=1, state=2, session=0, flag=0, setup=0, laps=0):
    data = bytearray(1532)
    struct.pack_into("<iii", data, 0, number, state, session)
    struct.pack_into("<i", data, 132, laps)
    struct.pack_into("<i", data, 1224, flag)
    struct.pack_into("<i", data, 1256, setup)
    return data


class DecodeTests(unittest.TestCase):
    def test_acc_finish_line_fields_can_arrive_in_either_order(self):
        for counter_first in (True, False):
            reader = ACCReader()
            previous = SessionInfo(lap=1, lap_time=100, distance=.999, uid="race")
            reader.publish_session_info(previous, 10)
            transitional = SessionInfo(lap=2 if counter_first else 1,
                lap_time=100 if counter_first else 0, distance=1, uid="race")
            self.assertFalse(reader.publish_session_info(transitional, 10.02))
            self.assertEqual(reader.session_info, previous)
            next_lap = SessionInfo(lap=2, lap_time=.07, distance=.0003, uid="race")
            self.assertTrue(reader.publish_session_info(next_lap, 10.07))
            self.assertEqual(reader.session_info, next_lap)

    def test_acc_genuine_reset_is_not_held_indefinitely(self):
        reader = ACCReader()
        reader.publish_session_info(SessionInfo(lap=1, lap_time=100, distance=.999), 10)
        reset = SessionInfo(lap=1, lap_time=0, distance=0)
        self.assertFalse(reader.publish_session_info(reset, 10.1))
        self.assertTrue(reader.publish_session_info(reset, 11))
        self.assertEqual(reader.session_info, reset)

    def test_documented_binary_offsets(self):
        self.assertEqual(C.sizeof(Physics), 368)
        s = decode(packet(), 15)
        self.assertAlmostEqual(s.throttle, .8)
        self.assertAlmostEqual(s.brake, .4)
        self.assertAlmostEqual(s.clutch, .2)
        self.assertAlmostEqual(s.ffb, -.7)
        self.assertEqual(s.degrees(900), -225)
        self.assertEqual(s.speed, 150)

    def test_invalid_values_are_safe(self):
        s = decode(packet(throttle=float("nan"), brake=2, clutch=-4,
                          steer=float("inf"), ffb=-3), 15)
        self.assertEqual((s.throttle, s.brake, s.clutch, s.steering, s.ffb), (0, 1, 0, 0, -1))


@unittest.skipUnless(sys.platform == "win32", "Windows shared memory")
class NativeMappingTests(unittest.TestCase):
    def setUp(self):
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.CreateFileMappingW.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR]
        self.api.CreateFileMappingW.restype = W.HANDLE
        self.api.MapViewOfFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.c_size_t]
        self.api.MapViewOfFile.restype = C.c_void_p
        self.api.UnmapViewOfFile.argtypes = [C.c_void_p]
        self.api.CloseHandle.argtypes = [W.HANDLE]
        self.names = {key: f"Local\\ACCOverlayTest_{uuid.uuid4().hex}_{key}" for key in ("physics", "graphics")}
        self.created = []
        self.reader = ACCReader()
        def test_mapping(name, size):
            key = name.rsplit("_", 1)[1]
            if key not in self.names:
                raise OSError("Optional static mapping is unavailable")
            return ReadOnlyMapping(self.names[key], size)
        self.reader_patch = patch("telemetry.ReadOnlyMapping", side_effect=test_mapping)
        self.reader_patch.start()

    def make_page(self, key, data):
        handle = self.api.CreateFileMappingW(W.HANDLE(-1), None, 4, 0, len(data), self.names[key])
        self.assertTrue(handle)
        address = self.api.MapViewOfFile(handle, 2, 0, 0, len(data))
        self.assertTrue(address)
        self.created.append((handle, address))
        C.memmove(address, bytes(data), len(data))
        return address

    def tearDown(self):
        self.reader.close()
        self.reader_patch.stop()
        for handle, address in self.created:
            self.api.UnmapViewOfFile(address)
            self.api.CloseHandle(handle)

    def test_missing_page_is_not_created(self):
        self.assertIsNone(self.reader.poll(10))
        self.assertEqual(self.reader.status, "WAITING FOR ACC")
        with self.assertRaises(OSError):
            ReadOnlyMapping(self.names["physics"], 368)

    def test_live_pause_replay_stale_and_reconnect(self):
        physics = self.make_page("physics", packet())
        graphics = self.make_page("graphics", graphics_packet())
        self.assertAlmostEqual(self.reader.poll(10).throttle, .8)
        self.assertIsNone(self.reader.poll(10.1))  # No duplicate packet.
        C.memmove(graphics, bytes(graphics_packet(2, 3)), 1532)
        self.assertIsNone(self.reader.poll(10.2))
        self.assertEqual(self.reader.status, "PAUSED")
        C.memmove(graphics, bytes(graphics_packet(3, 1)), 1532)
        C.memmove(physics, bytes(packet(2)), 368)
        self.assertIsNone(self.reader.poll(10.3))
        self.assertEqual(self.reader.status, "REPLAY")
        C.memmove(graphics, bytes(graphics_packet(4, 2)), 1532)
        C.memmove(physics, bytes(packet(3)), 368)
        self.assertIsNotNone(self.reader.poll(10.4))
        self.assertIsNone(self.reader.poll(11))
        self.assertEqual(self.reader.status, "NO NEW TELEMETRY")
        self.reader.poll(13)
        self.assertIsNone(self.reader.physics)
        C.memmove(physics, bytes(packet(4)), 368)
        self.assertEqual(self.reader.poll(14).packet_id, 4)

    def test_acc_setup_and_race_finish_while_physics_keeps_updating(self):
        self.assertEqual(C.sizeof(Graphics), 1532)
        self.assertEqual(Graphics.flag.offset, 1224)
        self.assertEqual(Graphics.setup_menu.offset, 1256)
        physics = self.make_page("physics", packet())
        graphics = self.make_page("graphics", graphics_packet(session=2, setup=1))
        self.assertIsNone(self.reader.poll(10))
        self.assertEqual(self.reader.status, "IN MENUS")
        for number, flag, laps, expected in ((2, 7, 0, "LIVE"), (3, 5, 5, "SESSION ENDED"),
                                             (4, 0, 5, "SESSION ENDED"), (5, 7, 0, "LIVE")):
            C.memmove(physics, bytes(packet(number)), 368)
            C.memmove(graphics, bytes(graphics_packet(number, session=2, flag=flag, laps=laps)), 1532)
            sample = self.reader.poll(10 + number / 10)
            self.assertEqual(self.reader.status, expected)
            self.assertEqual(sample is not None, expected == "LIVE")

    def test_acc_flag_changes_without_new_physics_packet(self):
        self.make_page("physics", packet())
        graphics = self.make_page("graphics", graphics_packet(flag=7))
        self.assertIsNotNone(self.reader.poll(10))
        self.assertEqual(self.reader.flag, "green")
        C.memmove(graphics, bytes(graphics_packet(flag=1)), 1532)
        self.assertIsNone(self.reader.poll(10.1))
        self.assertEqual(self.reader.flag, "blue")
        self.assertEqual(self.reader.flag_time, 10.1)

    def test_acc_lap_metadata_and_optional_static_names(self):
        self.names["static"] = f"Local\\ACCOverlayTest_{uuid.uuid4().hex}_static"
        self.make_page("physics", packet())
        data = graphics_packet()
        graphics = Graphics.from_buffer_copy(data)
        graphics.completed_laps = 3
        graphics.current_time = 25000
        graphics.last_time = 86392
        graphics.normalized_position = .25
        graphics.valid_lap = 1
        self.make_page("graphics", bytes(graphics))
        static = bytearray(200)
        static[68:84] = "Test car".encode("utf-16-le")
        static[134:158] = "Test circuit".encode("utf-16-le")
        self.make_page("static", bytes(static))
        self.reader.poll(10)
        info = self.reader.session_info
        self.assertEqual((info.lap, info.lap_time, info.last_lap_time), (4, 25, 86.392))
        self.assertEqual(info.distance, .25)
        self.assertEqual((info.track, info.car), ("Test circuit", "Test car"))
        self.assertTrue(info.lap_valid)

    def test_acc_sector_fuel_race_gaps_and_nearby_car(self):
        physics = packet()
        struct.pack_into("<f", physics, 12, 8.5)
        self.make_page("physics", physics)
        graphics = Graphics.from_buffer_copy(graphics_packet(session=2))
        graphics.sector = 1
        graphics.last_sector = 32000
        graphics.fuel_per_lap = 2.5
        graphics.fuel_laps = 3.4
        graphics.position = 5
        graphics.missing_pits = 1
        graphics.active_cars = 2
        graphics.player_id = 42
        graphics.car_ids[0], graphics.car_ids[1] = 42, 91
        for index, value in enumerate((100, 0, 100, 106, 0, 108)):
            graphics.coordinates[index] = value
        data = bytearray(bytes(graphics)) + bytearray(56)
        struct.pack_into("<ii", data, 1580, 1234, 5678)
        self.make_page("graphics", data)
        self.assertIsNotNone(self.reader.poll(10))
        info = self.reader.session_info
        self.assertEqual((info.sector, info.sector_last, info.fuel, info.race_position), (2, 32, 8.5, 5))
        self.assertAlmostEqual(info.fuel_laps, 3.4, places=5)
        self.assertEqual(info.nearest_car, 10)
        self.assertEqual((info.gap_ahead, info.gap_behind, info.mandatory_pits), (1.234, 5.678, 1))

    def test_long_pause_does_not_turn_into_disconnection(self):
        self.make_page("physics", packet())
        self.make_page("graphics", graphics_packet(state=3))
        self.reader.poll(10)
        self.reader.poll(30)
        self.assertEqual(self.reader.status, "PAUSED")
        self.assertIsNotNone(self.reader.physics)

    def test_acc_clock_reset_before_counter_preserves_completed_lap(self):
        physics = self.make_page("physics", packet())
        graphics = self.make_page("graphics", graphics_packet())
        store = SessionStore(":memory:")
        capture = SessionCapture(store)
        def update(number, lap, clock, distance, now, last=0):
            data = Graphics.from_buffer_copy(graphics_packet(number, laps=lap - 1))
            data.current_time = round(clock * 1000)
            data.last_time = round(last * 1000)
            data.normalized_position = distance
            data.valid_lap = 1
            C.memmove(graphics, bytes(data), 1532)
            C.memmove(physics, bytes(packet(number)), 368)
            sample = self.reader.poll(now)
            if sample:
                from dataclasses import replace
                sample = replace(sample, session=self.reader.session_info)
            capture.observe(self.reader.status, sample, self.reader.session_info, now)
            return sample
        try:
            for index in range(800):
                update(index + 1, 1, index / 20, index / 800, 100 + index / 20)
            self.assertIsNone(update(801, 1, 0, 1, 140, 40))
            self.assertIsNotNone(update(802, 2, .07, .0003, 140.07, 40))
            capture.finish("Test finish", 141)
            report = store.report(capture.latest)
            self.assertEqual(report["valid_laps"], 1)
            self.assertEqual(report["best_lap"]["lap_time"], 40)
            self.assertEqual(len(store.points(capture.latest, 1)), 800)
        finally:
            store.close()


class StorageTests(unittest.TestCase):
    def test_settings_recovery_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            self.assertEqual(load_settings(path), DEFAULTS)
            for text in ("bad json", "[]", "null", '{"scale":999,"rotation":"bad"}'):
                path.write_text(text)
                self.assertEqual(load_settings(path), DEFAULTS)
            settings = dict(DEFAULTS, x=-500, scale=1.5, invert_steering=True)
            save_settings(settings, path)
            self.assertEqual(load_settings(path), settings)

    def test_per_game_ranges_and_moza_settings_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({"moza_sync": False, "rotation_by_game":
                            {"acc": 540, "f125": 320, "ams2": True, "lmu": -1}}))
            settings = load_settings(path)
            self.assertFalse(settings["moza_sync"])
            self.assertEqual(settings["rotation_by_game"], {"acc": 540, "f125": 320})
            self.assertEqual(DEFAULTS["rotation_by_game"], {})

    def test_recording_signed_values_and_unique_files(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = Recorder()
            recorder.start(Path(directory), demo=True)
            first = recorder.path
            sample = Sample(time.monotonic(), 42, 1, .5, .2, -.75, -.5, 210, "DEMO")
            recorder.write(sample, 900)
            recorder.stop()
            with first.open(newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 1)
            self.assertNotIn("clutch", rows[0])
            self.assertEqual(rows[0]["source"], "DEMO")
            self.assertEqual(float(rows[0]["ffb_signed"]), -.75)
            self.assertEqual(float(rows[0]["steering_degrees_estimated"]), -225)
            self.assertGreaterEqual(float(rows[0]["elapsed_s"]), 0)
            self.assertFalse(recorder.active)
            recorder.start(Path(directory), demo=True)
            recorder.stop()
            self.assertNotEqual(first, recorder.path)


if __name__ == "__main__":
    unittest.main()
