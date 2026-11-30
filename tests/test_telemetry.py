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
from telemetry import ACCReader, Physics, ReadOnlyMapping, Sample, decode


def packet(number=1, throttle=.8, brake=.4, clutch=.2, steer=-.5, ffb=-.7):
    data = bytearray(368)
    for fmt, offset, value in [("i", 0, number), ("f", 4, throttle), ("f", 8, brake),
                               ("f", 24, steer), ("f", 28, 150), ("f", 308, ffb),
                               ("f", 364, clutch)]:
        struct.pack_into("<" + fmt, data, offset, value)
    return data


class DecodeTests(unittest.TestCase):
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
        self.reader_patch = patch("telemetry.ReadOnlyMapping", side_effect=lambda name, size:
                                 ReadOnlyMapping(self.names[name.rsplit("_", 1)[1]], size))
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
        graphics = self.make_page("graphics", struct.pack("<iii", 1, 2, 0))
        self.assertAlmostEqual(self.reader.poll(10).throttle, .8)
        self.assertIsNone(self.reader.poll(10.1))  # No duplicate packet.
        C.memmove(graphics, struct.pack("<iii", 2, 3, 0), 12)
        self.assertIsNone(self.reader.poll(10.2))
        self.assertEqual(self.reader.status, "PAUSED")
        C.memmove(graphics, struct.pack("<iii", 3, 1, 0), 12)
        C.memmove(physics, bytes(packet(2)), 368)
        self.assertIsNone(self.reader.poll(10.3))
        self.assertEqual(self.reader.status, "REPLAY")
        C.memmove(graphics, struct.pack("<iii", 4, 2, 0), 12)
        C.memmove(physics, bytes(packet(3)), 368)
        self.assertIsNotNone(self.reader.poll(10.4))
        self.assertIsNone(self.reader.poll(11))
        self.assertEqual(self.reader.status, "NO NEW TELEMETRY")
        self.reader.poll(13)
        self.assertIsNone(self.reader.physics)
        C.memmove(physics, bytes(packet(4)), 368)
        self.assertEqual(self.reader.poll(14).packet_id, 4)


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
