import csv
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import socket
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from games import AMS2Reader, F125Reader, LMULock, LMUReader, make_reader
from storage import Recorder, load_settings
from telemetry import ReadOnlyMapping, Sample


def ams_frame(sequence=2, state=2, version=14, race_state=2):
    data = bytearray(7324)
    struct.pack_into("<III", data, 0, version, 100, state)
    struct.pack_into("<I", data, 16, race_state)
    struct.pack_into("<ii", data, 20, 0, 1)
    struct.pack_into("<fff", data, 6428, .75, .25, -.4)
    struct.pack_into("<f", data, 6848, 50)
    struct.pack_into("<I", data, 7320, sequence)
    return bytes(data)


def lmu_frame(elapsed=12.5, player=2, has_player=True, phase=5, realtime=True, location=3, finish=0):
    data = bytearray(324824)
    struct.pack_into("<f", data, 68, -.8)
    data[96] = location
    data[1632 + 108] = phase
    data[1632 + 115] = realtime
    struct.pack_into("<i", data, 1632 + 104, 1)
    struct.pack_into("<i", data, 1632 + 560, 42)
    data[1632 + 560 + 103] = finish
    struct.pack_into("<BBB", data, 128464, 3, player, has_player)
    base = 128468 + 1888 * min(player, 3)
    struct.pack_into("<i", data, base, 42)
    struct.pack_into("<d", data, base + 12, elapsed)
    struct.pack_into("<ddd", data, base + 184, 0, 0, -50)
    struct.pack_into("<ddd", data, base + 388, .9, .3, -.25)
    return bytes(data)


def f1_packet(frame=1, player=4, session=123, session_time=None, kind=6, fmt=2025):
    size = {1: 753, 2: 1285, 3: 45, 6: 1352, 7: 1239, 8: 1042}[kind]
    data = bytearray(size)
    struct.pack_into("<HBBBBBQfIIBB", data, 0, fmt, 25, 1, 0, 1, kind,
                     session, frame / 60 if session_time is None else session_time, frame, frame, player, 255)
    if kind == 6 and player < 22:
        struct.pack_into("<Hfff", data, 29 + 60 * player, 250, .8, -.5, .2)
    if kind == 2 and player < 22:
        struct.pack_into("<BB", data, 29 + 57 * player + 44, 4, 2)
    return data


class AdapterTests(unittest.TestCase):
    def test_lmu_realtime_with_unpopulated_ui_location_is_live(self):
        reader = LMUReader()
        sample = reader.parse(lmu_frame(location=0, realtime=True), 10)[1]
        self.assertIsNotNone(sample)
        self.assertEqual(reader.status, "LIVE")
        self.assertEqual(sample.speed, 180)
        for options in ({"location": 0, "realtime": False}, {"location": 2}, {"location": 1}, {"location": 0, "phase": 9}):
            self.assertIsNone(reader.parse(lmu_frame(**options), 11)[1])

    def test_ams_session_metadata_and_garage(self):
        data = bytearray(ams_frame())
        struct.pack_into("<fI", data, 28 + 80, 1500, 0)
        struct.pack_into("<I", data, 28 + 88, 3)
        data[6444:6444 + 8] = b"Test car"
        data[6576:6576 + 12] = b"Test circuit"
        struct.pack_into("<f", data, 6704, 3000)
        struct.pack_into("<ff", data, 6720, 86.392, 43)
        reader = AMS2Reader()
        reader.parse(data, 10)
        info = reader.session_info
        self.assertEqual((info.lap, info.track, info.car), (4, "Test circuit", "Test car"))
        self.assertAlmostEqual(info.distance, .5)
        self.assertAlmostEqual(info.last_lap_time, 86.392, places=4)
        self.assertTrue(info.lap_valid)
        struct.pack_into("<I", data, 6808, 4)
        self.assertIsNone(reader.parse(data, 11)[1])
        self.assertEqual(reader.status, "IN GARAGE")

    def test_lmu_scoring_lap_metadata(self):
        data = bytearray(lmu_frame(elapsed=100))
        car = 128468 + 1888 * 2
        scoring = 1632 + 560
        struct.pack_into("<d", data, 1632 + 88, 6000)
        struct.pack_into("<h", data, scoring + 100, 4)
        struct.pack_into("<d", data, scoring + 104, 1500)
        struct.pack_into("<d", data, scoring + 168, 90)
        struct.pack_into("<d", data, car + 24, 80)
        data[car + 32:car + 40] = b"Test car"
        data[car + 96:car + 108] = b"Test circuit"
        data[car + 745] = 1
        reader = LMUReader()
        reader.parse(data, 10)
        info = reader.session_info
        self.assertEqual((info.lap, info.lap_time, info.last_lap_time), (5, 20, 90))
        self.assertEqual(info.distance, .25)
        self.assertFalse(info.lap_valid)
        self.assertEqual(info.track, "Test circuit")

    def test_f1_player_lap_timing_and_distance(self):
        reader = F125Reader()
        session = f1_packet(kind=1)
        struct.pack_into("<H", session, 33, 5000)
        session[36] = 0  # Melbourne
        reader.consume(session, 10)
        lap = f1_packet(kind=2)
        base = 29 + 57 * 4
        struct.pack_into("<II", lap, base, 86392, 25000)
        struct.pack_into("<f", lap, base + 20, 1250)
        lap[base + 33] = 5
        lap[base + 37] = 1
        reader.consume(lap, 10.1)
        info = reader.session_info
        self.assertEqual((info.lap, info.lap_time, info.last_lap_time), (5, 25, 86.392))
        self.assertEqual(info.distance, .25)
        self.assertFalse(info.lap_valid)
        self.assertEqual(info.track, "Melbourne")

    def test_ams_and_lmu_race_end_without_losing_telemetry_connection(self):
        ams = AMS2Reader()
        for state in (3, 4, 5, 6):
            self.assertIsNone(ams.parse(ams_frame(race_state=state), 10)[1])
            self.assertEqual(ams.status, "SESSION ENDED")
        self.assertIsNotNone(ams.parse(ams_frame(), 11)[1])
        lmu = LMUReader()
        for options in ({"phase": 7}, {"phase": 8}, {"finish": 1}, {"finish": 2}, {"finish": 3}):
            self.assertIsNone(lmu.parse(lmu_frame(**options), 10)[1])
            self.assertEqual(lmu.status, "SESSION ENDED")
        self.assertIsNotNone(lmu.parse(lmu_frame(), 11)[1])

    def test_f1_player_finish_and_garage_then_new_session(self):
        reader = F125Reader()
        lap = f1_packet(kind=2)
        reader.consume(lap, 10)
        self.assertIsNotNone(reader.consume(f1_packet(), 10))
        lap[29 + 57 * 4 + 45] = 3  # Primary player finished; other cars can still race.
        reader.consume(lap, 10.1)
        self.assertEqual(reader.status, "SESSION ENDED")
        self.assertIsNone(reader.consume(f1_packet(frame=2), 10.1))
        lap = f1_packet(kind=2, session=456)
        lap[29 + 57 * 4 + 44] = 0
        reader.consume(lap, 11)
        self.assertEqual(reader.status, "IN GARAGE")
        self.assertIsNone(reader.consume(f1_packet(frame=1, session=456), 11))
        lap[29 + 57 * 4 + 44] = 4
        reader.consume(lap, 12)
        self.assertIsNotNone(reader.consume(f1_packet(frame=2, session=456), 12))
        reader.consume(f1_packet(kind=8, session=456), 13)
        self.assertIsNone(reader.consume(f1_packet(frame=3, session=456), 13))
        self.assertEqual(reader.status, "SESSION ENDED")

    def test_ams_input_units_and_no_fake_ffb(self):
        reader = AMS2Reader()
        key, sample = reader.parse(ams_frame(), 10)
        self.assertEqual(key, 2)
        self.assertAlmostEqual(sample.throttle, .75)
        self.assertAlmostEqual(sample.brake, .25)
        self.assertAlmostEqual(sample.steering, -.4)
        self.assertEqual(sample.speed, 180)
        self.assertIsNone(sample.ffb)
        self.assertEqual(sample.game, "ams2")
        for state in (0, 1, 3, 4, 6, 7):
            self.assertIsNone(reader.parse(ams_frame(state=state), 10)[1])
        self.assertIsNone(reader.parse(ams_frame(version=99), 10)[1])
        self.assertIn("UNSUPPORTED", reader.status)

    def test_ams_seqlock_duplicates_and_reconnect(self):
        class Mapping:
            data = ams_frame()
            closed = False
            def read(self):
                return self.data
            def close(self):
                self.closed = True
        mapping = Mapping()
        reader = AMS2Reader()
        with patch("games.ReadOnlyMapping", return_value=mapping) as open_mapping:
            self.assertIsNotNone(reader.poll(10))
            self.assertIsNone(reader.poll(10.1))
            mapping.data = ams_frame(sequence=3)
            self.assertIsNone(reader.poll(10.2))  # Writer active.
            mapping.data = ams_frame(sequence=4)
            self.assertEqual(reader.poll(10.3).packet_id, 4)
            self.assertIsNone(reader.poll(13))
            self.assertTrue(mapping.closed)
            self.assertIsNone(reader.mapping)
            mapping.data = ams_frame(sequence=6)
            self.assertEqual(reader.poll(14).packet_id, 6)
            self.assertEqual(open_mapping.call_count, 2)
            reader.close()

    def test_lmu_selects_player_and_filters_session_states(self):
        reader = LMUReader()
        key, sample = reader.parse(lmu_frame(), 10)
        self.assertEqual(key, (42, 12.5))
        self.assertAlmostEqual(sample.throttle, .9)
        self.assertAlmostEqual(sample.brake, .3)
        self.assertAlmostEqual(sample.ffb, -.8)
        self.assertEqual(sample.steering, -.25)
        self.assertEqual(sample.speed, 180)
        self.assertEqual(sample.game, "lmu")
        for options in ({"phase": 9}, {"realtime": False}, {"has_player": False}, {"location": 2}, {"player": 255}, {"elapsed": float("nan")}):
            self.assertIsNone(reader.parse(lmu_frame(**options), 10)[1])

    def test_f1_player_selection_ordering_and_session_restart(self):
        reader = F125Reader()
        sample = reader.consume(f1_packet(), 10)
        self.assertAlmostEqual(sample.throttle, .8)
        self.assertAlmostEqual(sample.brake, .2)
        self.assertEqual(sample.steering, -.5)
        self.assertIsNone(sample.ffb)
        self.assertEqual(sample.game, "f125")
        self.assertIsNone(reader.consume(f1_packet(), 10.1))  # Duplicate.
        self.assertIsNone(reader.consume(f1_packet(frame=0), 10.2))
        self.assertIsNotNone(reader.consume(f1_packet(frame=2), 10.3))
        # A flashback can reduce session time while overall frame increases.
        self.assertIsNotNone(reader.consume(f1_packet(frame=3, session_time=0), 10.4))
        self.assertIsNotNone(reader.consume(f1_packet(frame=1, session=456), 10.5))

    def test_f1_pause_spectating_malformed_and_wrong_format(self):
        reader = F125Reader()
        for data in (b"", f1_packet()[:90], f1_packet(player=255)):
            self.assertIsNone(reader.consume(data, 10))
        self.assertIsNone(reader.consume(f1_packet(fmt=2026), 10))
        self.assertIn("2025", reader.status)
        session = f1_packet(kind=1)
        session[43] = 1  # m_gamePaused, header + 14.
        reader.consume(session, 10)
        self.assertIsNone(reader.consume(f1_packet(frame=2), 10.1))
        session[43], session[44] = 0, 1
        reader.consume(session, 10.2)
        self.assertIsNone(reader.consume(f1_packet(frame=3), 10.3))
        session[44] = 0
        reader.consume(session, 10.4)
        self.assertIsNotNone(reader.consume(f1_packet(frame=4), 10.5))
        # Frozen session time is not written as a new input sample.
        self.assertIsNone(reader.consume(f1_packet(frame=5, session_time=4 / 60), 10.6))

    def test_f1_real_udp_and_port_conflict(self):
        reader = F125Reader(port=0)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        second = None
        try:
            reader.poll(10)
            self.assertIsNotNone(reader.socket, reader.status)
            port = reader.socket.getsockname()[1]
            sender.sendto(f1_packet(), ("127.0.0.1", port))
            sample = None
            deadline = time.monotonic() + .5
            while sample is None and time.monotonic() < deadline:
                sample = reader.poll(10.1)
            self.assertIsNotNone(sample)
            second = F125Reader(port=port)
            self.assertIsNone(second.poll(10))
            self.assertIn("UNAVAILABLE", second.status)
            reader.poll(13)
            self.assertEqual(reader.status, "WAITING FOR F1 25 UDP")
        finally:
            reader.close()
            sender.close()
            if second:
                second.close()

    def test_csv_missing_ffb_is_empty_and_game_is_identified(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = Recorder()
            recorder.start(Path(directory), game="ams2")
            recorder.write(AMS2Reader().parse(ams_frame(), time.monotonic())[1], 540)
            recorder.stop()
            with recorder.path.open(newline="") as file:
                row = next(csv.DictReader(file))
            self.assertEqual(row["ffb_signed"], "")
            self.assertEqual(row["game"], "ams2")
            self.assertTrue(recorder.path.name.startswith("ams2_"))


@unittest.skipUnless(sys.platform == "win32", "Windows shared-memory synchronization")
class NativeLMUTests(unittest.TestCase):
    def test_real_native_lock_and_snapshot(self):
        api = C.WinDLL("kernel32", use_last_error=True)
        api.CreateFileMappingW.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR]
        api.CreateFileMappingW.restype = W.HANDLE
        api.MapViewOfFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.c_size_t]
        api.MapViewOfFile.restype = C.c_void_p
        api.UnmapViewOfFile.argtypes = [C.c_void_p]
        api.CloseHandle.argtypes = [W.HANDLE]
        api.CreateEventW.argtypes = [C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
        api.CreateEventW.restype = W.HANDLE
        api.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
        prefix = "Local\\OverlayLMUTest_" + uuid.uuid4().hex
        handles, addresses = [], []
        reader = LMUReader()
        lock = None
        try:
            for suffix, data in (("data", lmu_frame()), ("lock", struct.pack("<ii", 1, 0))):
                handle = api.CreateFileMappingW(W.HANDLE(-1), None, 4, 0, len(data), prefix + suffix)
                self.assertTrue(handle)
                handles.append(handle)
                address = api.MapViewOfFile(handle, 6, 0, 0, len(data))
                self.assertTrue(address)
                addresses.append(address)
                C.memmove(address, data, len(data))
            event = api.CreateEventW(None, False, False, prefix + "event")
            self.assertTrue(event)
            handles.append(event)
            lock = LMULock(prefix + "lock", prefix + "event")
            reader.mapping = ReadOnlyMapping(prefix + "data", LMUReader.SIZE)
            reader.lock = lock
            self.assertTrue(lock.acquire())
            self.assertIsNone(reader.snapshot())  # No unsafe copy while busy.
            lock.release()
            self.assertEqual(api.WaitForSingleObject(event, 0), 0)  # Wake SDK waiters.
            data = reader.snapshot()
            self.assertIsNotNone(data)
            self.assertEqual(C.c_int32.from_address(addresses[1] + 4).value, 0)
            self.assertAlmostEqual(reader.parse(data, 10)[1].throttle, .9)
        finally:
            reader.close()
            if lock:
                lock.close()
            for address in addresses:
                api.UnmapViewOfFile(address)
            for handle in handles:
                api.CloseHandle(handle)


if __name__ == "__main__":
    unittest.main()
