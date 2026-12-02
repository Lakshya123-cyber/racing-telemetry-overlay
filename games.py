"""Game adapters. ABI offsets verified against the installed AMS2 and LMU SDKs.

AMS2: Support/SharedMemory/AMS2_SharedMemoryExampleApp/SharedMemory.h (v14).
LMU: Support/SharedMemoryInterface/{SharedMemoryInterface,InternalsPlugin}.hpp.
F1: EA's Data Output from F1 25 v3 (2025 format, packet version 1).
See tools/inspect_sdk.py to recheck offsets after SDK updates.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import math
import socket
import struct
from dataclasses import replace

from telemetry import ACCReader, ReadOnlyMapping, Sample, SessionInfo, clamp, game_text, game_time, game_position
from raceflags import ams_flag, lmu_flag, set_flag

GAME_NAMES = {"acc": "ACC", "f125": "F1 25", "ams2": "Automobilista 2", "lmu": "Le Mans Ultimate"}
F1_TRACKS = {0: "Melbourne", 2: "Shanghai", 3: "Sakhir", 4: "Catalunya", 5: "Monaco",
             6: "Montreal", 7: "Silverstone", 9: "Hungaroring", 10: "Spa", 11: "Monza",
             12: "Singapore", 13: "Suzuka", 14: "Abu Dhabi", 15: "Texas", 16: "Brazil",
             17: "Austria", 19: "Mexico", 20: "Baku", 26: "Zandvoort", 27: "Imola",
             29: "Jeddah", 30: "Miami", 31: "Las Vegas", 32: "Losail",
             39: "Silverstone (Reverse)", 40: "Austria (Reverse)", 41: "Zandvoort (Reverse)"}


class IdleReader:
    status = "WAITING FOR GAME"

    def poll(self, now):
        return None

    def close(self):
        pass


def setup_help(game, port=20777):
    return {
        "acc": "ACC: enter a driving session. No telemetry setup is required.",
        "f125": ("F1 25 → Settings → Telemetry Settings:\n"
                 "UDP Telemetry: On; Broadcast Mode: Off\n"
                 f"IP: 127.0.0.1; Port: {port}; Send Rate: 60 Hz\n"
                 "UDP Format: 2025 (also when using the 2026 Season Pack).\n"
                 "If another app uses this port, change it in both the game and this overlay.\n"
                 "F1 UDP provides no final FFB output, so the FFB bar is unavailable."),
        "ams2": ("AMS2 → Options → System → Shared Memory: Project CARS 2.\n"
                 "Enter a driving session. UDP is not required.\n"
                 "AMS2's v14 shared memory provides no final FFB output; the FFB bar is unavailable."),
        "lmu": ("LMU: enter a driving session. Uses the game's native LMU_Data shared memory.\n"
                "No third-party shared-memory plugin is needed on current builds.\n"
                "Older builds without the native interface are unsupported.\n"
                "The FFB bar reads the game's FFBTorque signal."),
    }[game]


class SharedReader:
    """Connection, deduplication, and stale-page recovery for new adapters."""
    game = ""

    def __init__(self):
        self.mapping = None
        self.last_key = None
        self.last_update = 0.0
        self.next_connect = 0.0
        self.status = self.waiting
        self.flag = self.flag_time = None
        self.session_info = SessionInfo()

    @property
    def waiting(self):
        return "WAITING FOR " + GAME_NAMES[self.game].upper()

    def open(self):
        raise NotImplementedError

    def snapshot(self):
        return self.mapping.read()

    def poll(self, now):
        if self.mapping is None:
            if now < self.next_connect:
                return None
            self.next_connect = now + 1
            try:
                self.open()
            except OSError:
                self.close()
                self.status = self.waiting
                return None
            self.last_key = None
            self.last_update = now
        data = self.snapshot()
        if data is not None:
            key, sample = self.parse(data, now)
            if key != self.last_key:
                self.last_key = key
                self.last_update = now
                return sample
        if now - self.last_update > 2:
            self.close()
            if self.status in ("LIVE", "NO NEW TELEMETRY"):
                self.status = self.waiting
        elif now - self.last_update > .5 and self.status == "LIVE":
            self.status = "NO NEW TELEMETRY"
        return None

    def close(self):
        self.flag = self.flag_time = None
        if self.mapping:
            self.mapping.close()
            self.mapping = None


class AMS2Reader(SharedReader):
    game = "ams2"
    SIZE = 7324  # Prefix through mSequenceNumber, independent of tail additions.
    SEQUENCE = 7320

    def open(self):
        self.mapping = ReadOnlyMapping("$pcars2$", self.SIZE)

    def snapshot(self):
        for _ in range(3):
            data = self.mapping.read()
            sequence = struct.unpack_from("<I", data, self.SEQUENCE)[0]
            after = struct.unpack_from("<I", self.mapping.read(), self.SEQUENCE)[0]
            if not sequence & 1 and sequence == after:
                return data
        return None

    def parse(self, data, now):
        set_flag(self, None, now)
        version = struct.unpack_from("<I", data)[0]
        sequence = struct.unpack_from("<I", data, self.SEQUENCE)[0]
        if version != 14:
            self.status = f"UNSUPPORTED AMS2 MEMORY VERSION {version}"
            return sequence, None
        state = struct.unpack_from("<I", data, 8)[0]
        viewed, count = struct.unpack_from("<ii", data, 20)
        self.status = {2: "LIVE", 3: "PAUSED", 4: "IN MENUS", 6: "REPLAY", 7: "REPLAY"}.get(state, "WAITING FOR SESSION")
        race_state = struct.unpack_from("<I", data, 16)[0]
        track_length = game_time(struct.unpack_from("<f", data, 6704)[0])
        participant = 28 + viewed * 100 if 0 <= viewed < count <= 64 else None
        distance = struct.unpack_from("<f", data, participant + 80)[0] if participant is not None else None
        completed = struct.unpack_from("<I", data, participant + 88)[0] if participant is not None else None
        current_time = struct.unpack_from("<f", data, 6724)[0]
        track_parts = [game_text(data[6576:6640]), game_text(data[6640:6704])]
        garage = struct.unpack_from("<I", data, 6808)[0] == 4
        self.session_info = SessionInfo(
            lap=completed + 1 if completed is not None else None,
            lap_time=current_time if math.isfinite(current_time) and current_time >= 0 else None,
            last_lap_time=game_time(struct.unpack_from("<f", data, 6720)[0]),
            lap_valid=not bool(data[6712]),
            distance=game_position(distance, track_length),
            track=" · ".join(p for p in track_parts if p) or None, car=game_text(data[6444:6508]),
            track_length=track_length, in_garage=garage)
        if garage and self.status == "LIVE":
            self.status = "IN GARAGE"
        set_flag(self, ams_flag(struct.unpack_from("<I", data, 6800)[0]), now)
        if self.status == "LIVE" and race_state in (3, 4, 5, 6):
            self.status = "SESSION ENDED"
        if self.status != "LIVE" or not 0 <= viewed < count <= 64:
            if self.status == "LIVE":
                self.status = "WAITING FOR SESSION"
            return sequence, None
        throttle, brake, steering = struct.unpack_from("<fff", data, 6428)
        speed = struct.unpack_from("<f", data, 6848)[0]
        return sequence, Sample(now, sequence, clamp(throttle), clamp(brake), 0,
                                None, clamp(steering, -1, 1), clamp(speed * 3.6, 0, 1000), game=self.game)


class LMULock:
    """Use LMU's existing interprocess spin lock; never create game objects.

    The telemetry mapping stays read-only. Only the separate SDK synchronization
    page is writable. Failed nonblocking acquisition skips a sample.
    """
    def __init__(self, mapping_name="LMU_SharedMemoryLockData", event_name="LMU_SharedMemoryLockEvent"):
        import atomics
        self.mapping = None
        self.context = None
        self.event = None
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.OpenEventW.argtypes = [W.DWORD, W.BOOL, W.LPCWSTR]
        self.api.OpenEventW.restype = W.HANDLE
        self.api.SetEvent.argtypes = [W.HANDLE]
        self.api.SetEvent.restype = W.BOOL
        self.api.CloseHandle.argtypes = [W.HANDLE]
        try:
            self.mapping = ReadOnlyMapping(mapping_name, 8, writable=True)
            self.event = self.api.OpenEventW(2, False, event_name)
            if not self.event:
                raise C.WinError(C.get_last_error())
            self.buffer = (C.c_ubyte * 4).from_address(self.mapping.address + 4)
            context = atomics.atomicview(buffer=self.buffer, atype=atomics.INT)
            self.busy = context.__enter__()
            self.context = context
        except BaseException:
            self.close()
            raise

    def acquire(self):
        return self.busy.cmpxchg_strong(0, 1).success

    def release(self):
        self.busy.store(0)
        if C.c_int32.from_address(self.mapping.address).value > 0:
            self.api.SetEvent(self.event)

    def close(self):
        if self.context:
            self.context.__exit__(None, None, None)
            self.context = None
        if self.event:
            self.api.CloseHandle(self.event)
            self.event = None
        if self.mapping:
            self.mapping.close()
            self.mapping = None


class LMUReader(SharedReader):
    game = "lmu"
    SIZE = 324824
    SCORING = 1632
    TELEMETRY = 128464
    CAR_SIZE = 1888

    def __init__(self):
        super().__init__()
        self.lock = None
        self.packet = 0

    def open(self):
        if C.sizeof(C.c_void_p) != 8:
            raise OSError("LMU requires 64-bit Python")
        self.mapping = ReadOnlyMapping("LMU_Data", self.SIZE)
        self.lock = LMULock()

    def snapshot(self):
        if not self.lock.acquire():
            return None
        try:
            return self.mapping.read()
        finally:
            self.lock.release()

    def parse(self, data, now):
        set_flag(self, None, now)
        count, player, has_player = struct.unpack_from("<BBB", data, self.TELEMETRY)
        if not has_player or not 0 <= player < count <= 104:
            self.status = "WAITING FOR SESSION"
            return None, None
        base = self.TELEMETRY + 4 + player * self.CAR_SIZE
        slot = struct.unpack_from("<i", data, base)[0]
        elapsed = struct.unpack_from("<d", data, base + 12)[0]
        key = (slot, elapsed)
        phase = data[self.SCORING + 108]
        realtime = data[self.SCORING + 115]
        location = data[72 + 24]
        # Some LMU builds leave appInfo.mOptionsLocation at its default zero
        # even in the cockpit. Scoring's realtime flag remains authoritative.
        on_track = realtime and location in (0, 3)
        self.status = "PAUSED" if phase == 9 else "LIVE" if on_track else "REPLAY / MONITOR"
        if phase in (7, 8):
            self.status = "SESSION ENDED"
        scoring_count = struct.unpack_from("<i", data, self.SCORING + 104)[0]
        finish, blue, yellow = 0, False, phase == 6
        own_scoring = None
        if 0 < scoring_count <= 104:
            for index in range(scoring_count):
                scoring = self.SCORING + 560 + index * 584
                if struct.unpack_from("<i", data, scoring)[0] == slot:
                    own_scoring = scoring
                    finish = data[scoring + 103]
                    blue = data[scoring + 504] == 6
                    yellow = yellow or bool(data[scoring + 505])
                    if finish in (1, 2, 3) and self.status == "LIVE":
                        self.status = "SESSION ENDED"
                    break
        lap_number = struct.unpack_from("<i", data, base + 20)[0]
        if own_scoring is not None:
            lap_number = struct.unpack_from("<h", data, own_scoring + 100)[0] + 1
        lap_time = elapsed - struct.unpack_from("<d", data, base + 24)[0]
        track_length = game_time(struct.unpack_from("<d", data, self.SCORING + 88)[0])
        distance = struct.unpack_from("<d", data, own_scoring + 104)[0] if own_scoring is not None else None
        self.session_info = SessionInfo(
            lap=lap_number if lap_number >= 1 else None,
            lap_time=lap_time if math.isfinite(lap_time) and lap_time >= 0 else None,
            last_lap_time=game_time(struct.unpack_from("<d", data, own_scoring + 168)[0]) if own_scoring is not None else None,
            lap_valid=not bool(data[base + 745]),
            distance=game_position(distance, track_length),
            track=game_text(data[base + 96:base + 160]), car=game_text(data[base + 32:base + 96]),
            track_length=track_length, in_garage=location == 2 or not realtime)
        set_flag(self, lmu_flag(phase, finish, blue, yellow), now)
        if not math.isfinite(elapsed):
            self.status = "INVALID LMU TELEMETRY"
        if self.status != "LIVE":
            return key, None
        throttle, brake, steering = struct.unpack_from("<ddd", data, base + 388)
        velocity = struct.unpack_from("<ddd", data, base + 184)
        ffb = struct.unpack_from("<f", data, 68)[0]
        self.packet += 1
        return key, Sample(now, self.packet, clamp(throttle), clamp(brake), 0,
                           clamp(ffb, -1, 1) if math.isfinite(ffb) else None,
                           clamp(steering, -1, 1), clamp(math.hypot(*velocity) * 3.6, 0, 1000), game=self.game)

    def close(self):
        if self.lock:
            self.lock.close()
            self.lock = None
        super().close()


class F125Reader:
    game = "f125"
    HEADER = struct.Struct("<HBBBBBQfIIBB")

    def __init__(self, port=20777):
        self.port = port
        self.socket = None
        self.next_connect = 0.0
        self.last_update = 0.0
        self.session = None
        self.frame = None
        self.session_time = None
        self.paused = self.spectating = self.ended = False
        self.driver_status = self.result_status = None
        self.flag = self.flag_time = None
        self.fia_flag = None
        self.fia_flag_time = self.last_packet_time = None
        self.red_flag = self.checkered = False
        self.session_info = SessionInfo()
        self.status = "WAITING FOR F1 25 UDP"

    def update_flag(self, now):
        fresh = self.last_packet_time is not None and now - self.last_packet_time <= 1.5
        fia = self.fia_flag if self.fia_flag_time is not None and now - self.fia_flag_time <= 1.5 else None
        flag = "red" if self.red_flag else "checkered" if self.checkered else fia
        set_flag(self, flag if fresh else None, now)

    def activity_status(self):
        if self.ended or self.result_status in (3, 4, 5, 6, 7):
            return "SESSION ENDED"
        if self.paused:
            return "PAUSED"
        if self.spectating:
            return "SPECTATING"
        if self.driver_status == 0:
            return "IN GARAGE"
        if self.result_status in (0, 1):
            return "WAITING FOR SESSION"
        return None

    def consume(self, data, now):
        if len(data) < self.HEADER.size:
            return None
        fmt, year, major, minor, version, packet_type, session, session_time, frame, overall, player, secondary = self.HEADER.unpack_from(data)
        if fmt != 2025:
            self.status = "SET F1 UDP FORMAT TO 2025"
            return None
        if year != 25 or version != 1 or not math.isfinite(session_time):
            return None
        if packet_type not in (1, 2, 3, 6, 7, 8):
            return None
        expected = {1: 753, 2: 1285, 3: 45, 6: 1352, 7: 1239, 8: 1042}[packet_type]
        if len(data) != expected:
            return None
        if session != self.session:
            self.session = session
            self.frame = self.session_time = None
            self.paused = self.spectating = self.ended = False
            self.driver_status = self.result_status = None
            self.fia_flag = self.fia_flag_time = None
            self.red_flag = self.checkered = False
            self.session_info = SessionInfo(uid=str(session))
        self.last_packet_time = now
        self.update_flag(now)
        if packet_type == 7:
            if player < 22:
                value = struct.unpack_from("<b", data, 29 + player * 55 + 28)[0]
                self.fia_flag = {1: "green", 2: "blue", 3: "yellow"}.get(value)
                self.fia_flag_time = now
                self.update_flag(now)
            return None
        if packet_type == 1:
            self.paused, self.spectating = bool(data[29 + 14]), bool(data[29 + 15])
            track_id = struct.unpack_from("<b", data, 29 + 7)[0]
            length = struct.unpack_from("<H", data, 29 + 4)[0]
            formula = data[29 + 8]
            self.session_info = replace(self.session_info, track=F1_TRACKS.get(track_id, f"Track {track_id}"),
                                        track_length=length or None, car="F2" if formula == 2 else "F1")
            return None
        if packet_type == 2:
            if player < 22:
                self.driver_status, self.result_status = struct.unpack_from("<BB", data, 29 + player * 57 + 44)
                lap_base = 29 + player * 57
                last, current = struct.unpack_from("<II", data, lap_base)
                lap = data[lap_base + 33]
                distance = struct.unpack_from("<f", data, lap_base + 20)[0]
                length = self.session_info.track_length
                self.session_info = replace(self.session_info, lap=lap if lap >= 1 else None,
                                            lap_time=current / 1000, last_lap_time=game_time(last / 1000),
                                            lap_valid=not bool(data[lap_base + 37]),
                                            distance=game_position(distance, length),
                                            in_garage=self.driver_status == 0)
                if self.result_status == 3:
                    self.checkered = True
                self.update_flag(now)
                state = self.activity_status()
                if state:
                    self.status = state
            return None
        if packet_type == 8:
            self.ended = True
            self.status = "SESSION ENDED"
            return None
        if packet_type == 3:
            event = data[29:33]
            if event == b"SEND":
                self.ended = True
            elif event == b"SSTA":
                self.ended = False
                self.frame = self.session_time = None
                self.driver_status = self.result_status = None
                self.red_flag = self.checkered = False
                self.fia_flag = self.fia_flag_time = None
            elif event == b"RDFL":
                self.red_flag = True
            elif event == b"CHQF":
                self.checkered = True
            elif event == b"LGOT":
                self.red_flag = False
                self.fia_flag, self.fia_flag_time = "green", now
            elif event == b"FLBK":
                self.red_flag = self.checkered = False
            elif event == b"RTMT" and data[33] == player:
                self.ended = True
            self.update_flag(now)
            state = self.activity_status()
            if state:
                self.status = state
            return None
        if not 0 <= player < 22 or self.activity_status():
            return None
        if self.frame is not None:
            delta = (overall - self.frame) & 0xffffffff
            if not 0 < delta < 0x80000000:
                return None
        if session_time == self.session_time:
            return None
        speed, throttle, steering, brake = struct.unpack_from("<Hfff", data, 29 + player * 60)
        self.frame, self.session_time = overall, session_time
        self.last_update = now
        self.status = "LIVE"
        return Sample(now, overall, clamp(throttle), clamp(brake), 0, None,
                      clamp(steering, -1, 1), speed, game=self.game)

    def poll(self, now):
        if self.socket is None:
            if now < self.next_connect:
                return None
            self.next_connect = now + 1
            try:
                self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                self.socket.bind(("127.0.0.1", self.port))
                self.socket.setblocking(False)
                self.status = "WAITING FOR F1 25 UDP"
            except OSError as exc:
                self.close()
                self.status = f"UDP PORT {self.port} UNAVAILABLE ({exc.errno})"
                return None
        latest = None
        for _ in range(512):
            try:
                data, address = self.socket.recvfrom(65535)
            except BlockingIOError:
                break
            except OSError:
                self.close()
                self.status = "F1 UDP CONNECTION LOST"
                return None
            previous_session = self.session
            sample = self.consume(data, now)
            if self.session != previous_session:
                latest = None
            if sample:
                latest = sample
        state = self.activity_status()
        self.update_flag(now)
        if state:
            self.status = state
            return None
        if now - self.last_update > 2 and self.status in ("LIVE", "NO NEW TELEMETRY"):
            self.status = "WAITING FOR F1 25 UDP"
        elif now - self.last_update > .5 and self.status == "LIVE":
            self.status = "NO NEW TELEMETRY"
        return latest

    def close(self):
        self.flag = self.flag_time = None
        if self.socket:
            self.socket.close()
            self.socket = None


def make_reader(game, port=20777):
    if game == "f125":
        return F125Reader(port)
    return {"acc": ACCReader, "ams2": AMS2Reader, "lmu": LMUReader}[game]()
