"""Read ACC's Windows shared memory without creating phantom game mappings.

Layout reference: ACCSharedMemoryDocumentationV1.8.12, physics prefix through
clutch (4-byte packing). No game process access, injection, or UDP setup.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import math
import struct
import sys
import time
from raceflags import acc_flag, set_flag


class Physics(C.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [
        ("packet_id", C.c_int32), ("gas", C.c_float), ("brake", C.c_float),
        ("fuel", C.c_float), ("gear", C.c_int32), ("rpm", C.c_int32),
        ("steer", C.c_float), ("speed", C.c_float),
        ("velocity", C.c_float * 3), ("acc_g", C.c_float * 3),
        ("wheel_slip", C.c_float * 4), ("wheel_load", C.c_float * 4),
        ("wheel_pressure", C.c_float * 4), ("wheel_angular_speed", C.c_float * 4),
        ("tyre_wear", C.c_float * 4), ("tyre_dirty", C.c_float * 4),
        ("tyre_core_temp", C.c_float * 4), ("camber", C.c_float * 4),
        ("suspension", C.c_float * 4), ("drs", C.c_float), ("tc", C.c_float),
        ("heading", C.c_float), ("pitch", C.c_float), ("roll", C.c_float),
        ("cg_height", C.c_float), ("damage", C.c_float * 5),
        ("tyres_out", C.c_int32), ("pit_limiter", C.c_int32),
        ("abs", C.c_float), ("kers_charge", C.c_float), ("kers_input", C.c_float),
        ("auto_shifter", C.c_int32), ("ride_height", C.c_float * 2),
        ("turbo", C.c_float), ("ballast", C.c_float), ("air_density", C.c_float),
        ("air_temp", C.c_float), ("road_temp", C.c_float),
        ("angular_velocity", C.c_float * 3), ("final_ff", C.c_float),
        ("performance", C.c_float), ("engine_brake", C.c_int32),
        ("ers_recovery", C.c_int32), ("ers_power", C.c_int32),
        ("ers_heat", C.c_int32), ("ers_charging", C.c_int32),
        ("kers_kj", C.c_float), ("drs_available", C.c_int32),
        ("drs_enabled", C.c_int32), ("brake_temp", C.c_float * 4),
        ("clutch", C.c_float),
    ]


class Graphics(C.LittleEndianStructure):
    """ACC graphics prefix through global flags, including legacy fields."""
    _pack_ = 4
    _fields_ = [
        ("packet_id", C.c_int32), ("status", C.c_int32), ("session", C.c_int32),
        ("times", (C.c_uint16 * 15) * 4),
        ("completed_laps", C.c_int32), ("position", C.c_int32),
        ("current_time", C.c_int32), ("last_time", C.c_int32), ("best_time", C.c_int32),
        ("session_left", C.c_float), ("distance", C.c_float),
        ("in_pit", C.c_int32), ("sector", C.c_int32), ("last_sector", C.c_int32),
        ("laps", C.c_int32), ("tyre_compound", C.c_uint16 * 33),
        ("replay_multiplier", C.c_float), ("normalized_position", C.c_float),
        ("active_cars", C.c_int32), ("coordinates", C.c_float * 180),
        ("car_ids", C.c_int32 * 60), ("player_id", C.c_int32),
        ("penalty_time", C.c_float), ("flag", C.c_int32), ("penalty", C.c_int32),
        ("ideal_line", C.c_int32), ("pit_lane", C.c_int32), ("surface_grip", C.c_float),
        ("mandatory_pit", C.c_int32), ("wind_speed", C.c_float),
        ("wind_direction", C.c_float), ("setup_menu", C.c_int32),
        ("displays_and_assists", C.c_int32 * 6), ("fuel_per_lap", C.c_float),
        ("lights", C.c_int32 * 3), ("exhaust_temperature", C.c_float),
        ("wipers_and_stints", C.c_int32 * 5), ("used_fuel", C.c_float),
        ("delta_string", C.c_uint16 * 15), ("delta_time", C.c_int32),
        ("estimated_string", C.c_uint16 * 15), ("estimated_time", C.c_int32),
        ("delta_positive", C.c_int32), ("split", C.c_int32), ("valid_lap", C.c_int32),
        ("fuel_laps", C.c_float), ("track_status", C.c_uint16 * 33),
        ("missing_pits", C.c_int32), ("clock", C.c_float),
        ("direction_lights", C.c_int32 * 2), ("global_yellow", C.c_int32),
        ("sector_yellow", C.c_int32 * 3), ("global_white", C.c_int32),
        ("global_green", C.c_int32), ("global_checkered", C.c_int32), ("global_red", C.c_int32),
    ]


def clamp(value: float, low: float = 0, high: float = 1) -> float:
    return max(low, min(high, value)) if math.isfinite(value) else 0.0


@dataclass(frozen=True)
class SessionInfo:
    lap: int | None = None
    lap_time: float | None = None
    last_lap_time: float | None = None
    lap_valid: bool | None = None
    distance: float | None = None
    track: str | None = None
    car: str | None = None
    track_length: float | None = None
    uid: str | None = None
    in_garage: bool = False
    sector: int | None = None
    sector_last: float | None = None
    fuel: float | None = None
    fuel_per_lap: float | None = None
    fuel_laps: float | None = None
    session_type: int | None = None
    race_position: int | None = None
    in_pit: bool = False
    nearest_car: float | None = None
    gap_ahead: float | None = None
    gap_behind: float | None = None
    mandatory_pits: int | None = None
    caution: bool = False


def game_time(value):
    return value if math.isfinite(value) and value > 0 else None


def game_position(distance, length):
    if distance is None or not length or not math.isfinite(distance):
        return None
    value = distance / length
    return value if math.isfinite(value) and 0 <= value <= 1 else None


def game_text(data, utf16=False):
    text = bytes(data).decode("utf-16-le" if utf16 else "utf-8", errors="replace").split("\0", 1)[0].strip()
    return text or None


def nearest_opponent(graphics):
    count = graphics.active_cars
    if not 1 <= count <= 60:
        return None
    own = next((index for index in range(count) if graphics.car_ids[index] == graphics.player_id), None)
    if own is None:
        return None
    origin = tuple(graphics.coordinates[own * 3 + axis] for axis in range(3))
    if not all(math.isfinite(value) for value in origin):
        return None
    distances = []
    for index in range(count):
        if index == own or graphics.car_ids[index] == graphics.player_id:
            continue
        position = tuple(graphics.coordinates[index * 3 + axis] for axis in range(3))
        if not all(math.isfinite(value) for value in position) or position == (0, 0, 0):
            continue
        distance = math.dist(origin, position)
        if distance > .1:
            distances.append(distance)
    return min(distances) if distances else None


@dataclass(frozen=True)
class Sample:
    timestamp: float
    packet_id: int
    throttle: float
    brake: float
    clutch: float
    ffb: float | None
    steering: float
    speed: float = 0.0
    status: str = "LIVE"
    game: str = "acc"
    session: SessionInfo | None = None

    def degrees(self, rotation: int) -> float:
        return self.steering * rotation / 2


def decode(data: bytes, timestamp: float, status: str = "LIVE") -> Sample:
    p = Physics.from_buffer_copy(data)
    return Sample(timestamp, p.packet_id, clamp(p.gas), clamp(p.brake),
                  clamp(p.clutch), clamp(p.final_ff, -1, 1),
                  clamp(p.steer, -1, 1), clamp(p.speed, 0, 1000), status)


class ReadOnlyMapping:
    def __init__(self, name: str, size: int, *, writable=False):
        self.handle = None
        self.address = None
        self.size = size
        if sys.platform != "win32":
            raise OSError("Shared memory requires Windows")
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.OpenFileMappingW.argtypes = [W.DWORD, W.BOOL, W.LPCWSTR]
        self.api.OpenFileMappingW.restype = W.HANDLE
        self.api.MapViewOfFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.c_size_t]
        self.api.MapViewOfFile.restype = C.c_void_p
        self.api.UnmapViewOfFile.argtypes = [C.c_void_p]
        self.api.UnmapViewOfFile.restype = W.BOOL
        self.api.CloseHandle.argtypes = [W.HANDLE]
        self.api.CloseHandle.restype = W.BOOL
        access = 6 if writable else 4  # Read/write is used only for LMU's lock page.
        self.handle = self.api.OpenFileMappingW(access, False, name)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        self.address = self.api.MapViewOfFile(self.handle, access, 0, 0, size)
        if not self.address:
            error = C.get_last_error()
            self.close()
            raise C.WinError(error)

    def read(self) -> bytes:
        return C.string_at(self.address, self.size)

    def close(self):
        if self.address:
            self.api.UnmapViewOfFile(self.address)
            self.address = None
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


class ACCReader:
    def __init__(self):
        self.physics = self.graphics = None
        self.last_packet = None
        self.last_update = 0.0
        self.next_connect = 0.0
        self.status = "WAITING FOR ACC"
        self.race_finished = False
        self.last_session = None
        self.completed_laps = 0
        self.flag = self.flag_time = None
        self.statics = None
        self.static_retry = 0.0
        self.session_info = SessionInfo()
        self.boundary_since = None

    def publish_session_info(self, info, now):
        """ACC can publish the clock, lap counter, and position across updates.

        Hold the finish-line transition briefly rather than exposing a false
        same-lap rewind to the recorder. Genuine resets still pass after timeout.
        """
        previous = self.session_info
        same_session = previous.uid == info.uid
        if not same_session or previous.lap is None or info.lap is None:
            self.boundary_since = None
        elif info.lap_time is not None and previous.lap_time is not None:
            near_finish = any(value is not None and value >= .9 for value in (previous.distance, info.distance))
            clock_first = (info.lap == previous.lap and previous.lap_time - info.lap_time > 1
                           and info.lap_time < 1 and near_finish)
            counter_first = (info.lap == previous.lap + 1 and
                             ((info.distance is not None and info.distance >= .99) or
                              (previous.lap_time > 1 and info.lap_time > max(1, previous.lap_time - 1))))
            if self.boundary_since is None and (clock_first or counter_first):
                self.boundary_since = now
            if self.boundary_since is not None:
                coherent = (info.lap == previous.lap + 1 and info.lap_time <= 1
                            and info.distance is not None and info.distance <= .03)
                if not coherent and now - self.boundary_since < .75:
                    return False
                self.boundary_since = None
        self.session_info = info
        return True

    def poll(self, now: float) -> Sample | None:
        if self.physics is None:
            if now < self.next_connect:
                return None
            self.next_connect = now + 1
            try:
                self.physics = ReadOnlyMapping("Local\\acpmf_physics", C.sizeof(Physics))
                try:
                    self.graphics = ReadOnlyMapping("Local\\acpmf_graphics", 1588)
                except OSError:
                    self.graphics = ReadOnlyMapping("Local\\acpmf_graphics", C.sizeof(Graphics))
                self.last_update = now
                self.last_packet = None
            except OSError:
                self.close()
                self.status = "WAITING FOR ACC"
                return None
        raw_graphics = self.graphics.read()
        graphics = Graphics.from_buffer_copy(raw_graphics)
        if self.statics is None and now >= self.static_retry:
            self.static_retry = now + 1
            try:
                self.statics = ReadOnlyMapping("Local\\acpmf_static", 200)
            except OSError:
                pass
        static = self.statics.read() if self.statics else None
        position = graphics.normalized_position
        def gap(offset):
            value = struct.unpack_from("<i", raw_graphics, offset)[0] if len(raw_graphics) >= 1588 else 0
            return value / 1000 if 0 < value < 3600000 else None
        info = SessionInfo(
            lap=graphics.completed_laps + 1 if graphics.completed_laps >= 0 else None,
            lap_time=graphics.current_time / 1000 if graphics.current_time >= 0 else None,
            last_lap_time=game_time(graphics.last_time / 1000), lap_valid=bool(graphics.valid_lap),
            distance=position if math.isfinite(position) and 0 <= position <= 1 else None,
            track=game_text(static[134:200], True) if static else None,
            car=game_text(static[68:134], True) if static else None,
            uid=f"{graphics.session}:{graphics.wipers_and_stints[4]}", in_garage=bool(graphics.setup_menu),
            sector=graphics.sector + 1 if 0 <= graphics.sector <= 2 else None,
            sector_last=game_time(graphics.last_sector / 1000),
            fuel_per_lap=game_time(graphics.fuel_per_lap), fuel_laps=game_time(graphics.fuel_laps),
            session_type=graphics.session, race_position=graphics.position if graphics.position > 0 else None,
            in_pit=bool(graphics.in_pit or graphics.pit_lane), nearest_car=nearest_opponent(graphics),
            gap_ahead=gap(1580), gap_behind=gap(1584),
            mandatory_pits=graphics.missing_pits if graphics.session == 2 and 0 <= graphics.missing_pits < 100 else None,
            caution=acc_flag(graphics) not in (None, "green"))
        if graphics.status == 2 and not graphics.setup_menu:
            metadata_ready = self.publish_session_info(info, now)
        else:
            self.session_info = info
            self.boundary_since = None
            metadata_ready = True
        set_flag(self, acc_flag(graphics), now)
        state = graphics.status
        if state == 0 or graphics.session != self.last_session or graphics.completed_laps < self.completed_laps:
            self.race_finished = False
        self.last_session = graphics.session
        self.completed_laps = graphics.completed_laps
        if graphics.session == 2 and graphics.flag == 5:
            self.race_finished = True
        self.status = {0: "WAITING FOR SESSION", 1: "REPLAY", 2: "LIVE", 3: "PAUSED"}.get(state, "WAITING FOR SESSION")
        if self.status == "LIVE":
            if graphics.setup_menu:
                self.status = "IN MENUS"
            elif self.race_finished:
                self.status = "SESSION ENDED"  # Player's race chequered flag.
        if not metadata_ready and self.status in ("LIVE", "SESSION ENDED"):
            self.status = "LIVE"  # Finalize the crossing before ending the capture.
        # A writer may update while copying. Retry if its sequence changes.
        data = None
        for _ in range(3):
            candidate = self.physics.read()
            if candidate[:4] == self.physics.read()[:4]:
                data = candidate
                break
        if data is None:
            return None
        packet = int.from_bytes(data[:4], "little", signed=True)
        changed = packet != self.last_packet
        if changed:
            self.last_packet = packet
            self.last_update = now
        if now - self.last_update > 2 and self.status != "PAUSED":
            self.close()  # Release old pages so a restarted game can be discovered.
            self.status = "WAITING FOR ACC"
            return None
        if self.status != "LIVE" or not changed or not metadata_ready:
            if self.status == "LIVE" and now - self.last_update > 0.5:
                self.status = "NO NEW TELEMETRY"
            return None
        sample = decode(data, now)
        fuel = Physics.from_buffer_copy(data).fuel
        if math.isfinite(fuel) and 0 <= fuel <= 1000:
            from dataclasses import replace
            self.session_info = replace(self.session_info, fuel=fuel)
        return sample

    def close(self):
        for mapping in (self.physics, self.graphics, self.statics):
            if mapping:
                mapping.close()
        self.physics = self.graphics = None
        self.statics = None
        self.boundary_since = None
        self.flag = self.flag_time = None


class DemoReader:
    status = "DEMO"

    def __init__(self):
        self.start = time.monotonic()
        self.packet = 0
        self.flag = self.flag_time = None

    def poll(self, now: float) -> Sample:
        t = now - self.start
        set_flag(self, ("green", "yellow", "blue", "red", "checkered", None)[int(t // 4) % 6], now)
        phase = (t % 9) / 9
        throttle = clamp((phase - 0.54) * 10) if phase > 0.3 else 1.0
        brake = clamp(math.sin((phase - 0.32) / 0.23 * math.pi)) if 0.32 < phase < 0.55 else 0
        steer = 0.55 * math.sin(t * 0.8) * (0.25 + brake * 0.75)
        self.packet += 1
        return Sample(now, self.packet, throttle, brake,
                      0.7 * max(0, 1 - abs(phase - 0.57) * 40),
                      clamp(steer * 1.3 + math.sin(t * 38) * 0.06, -1, 1),
                      steer, 150 + 65 * math.sin(t * 0.7), "DEMO",
                      session=SessionInfo(lap=int(t // 45) + 1, lap_time=t % 45,
                                          last_lap_time=45 if t >= 45 else None, lap_valid=True,
                                          distance=(t % 45) / 45, track="Demo circuit", car="Demo car",
                                          track_length=3000, uid="demo"))

    def close(self):
        pass
