"""ACC sector and learned corner-zone report analysis.

Zone numbers are learned driving segments, not official circuit turn numbers.
Time differences are measurements; input differences do not prove causation.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math

from references import ReferenceLap


@dataclass(frozen=True)
class CornerZone:
    number: int
    start: float
    end: float


def learn_zones(reference):
    points = reference.points
    zones, start, stable_since = [], None, None
    for index, point in enumerate(points):
        active = point["brake"] >= .1 or abs(point["steering"]) >= .15
        if start is None:
            if active:
                lead = bisect_left(reference.clocks, max(0, point["lap_time"] - 1))
                start = points[lead]["distance"]
        else:
            settled = point["throttle"] >= .9 and point["brake"] < .05 and abs(point["steering"]) <= .1
            if settled:
                if stable_since is None:
                    stable_since = point["lap_time"]
                if point["lap_time"] - stable_since >= .7:
                    if point["distance"] - start >= .002:
                        zones.append((start, point["distance"]))
                    start, stable_since = None, None
            else:
                stable_since = None
    if start is not None and 1 - start >= .002:
        zones.append((start, 1.0))
    merged = []
    for start, end in zones:
        if merged and reference.time_at(start) - reference.time_at(merged[-1][1]) < 1:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return [CornerZone(index + 1, start, end) for index, (start, end) in enumerate(merged)]


def sector_times(points, lap_time):
    times = {1: None, 2: None, 3: None}
    previous = None
    pending = None
    for point in points:
        current = point.get("sector")
        value = point.get("sector_last")
        if previous in (1, 2) and current == previous + 1:
            pending = (previous, point["lap_time"] + .25)
        if pending and current == pending[0] + 1 and point["lap_time"] <= pending[1] and value and math.isfinite(value) and value > 0:
            # Use the settled split if index and split arrive on adjacent updates.
            times[pending[0]] = value
        if current is not None:
            previous = current
    if lap_time and times[1] and times[2]:
        final = lap_time - times[1] - times[2]
        if 0 < final < lap_time:
            times[3] = final
    return times


def affected(point):
    return bool(point.get("compromised") or point.get("in_pit") or point.get("caution")
        or (point.get("nearest_car") is not None and point["nearest_car"] < 25)
        or any(point.get(name) is not None and point[name] < 1 for name in ("gap_ahead", "gap_behind")))


def _at(points, distance, field="lap_time"):
    if not points or any(point["distance"] is None for point in points):
        return None
    distances = [point["distance"] for point in points]
    index = bisect_right(distances, distance)
    if index == 0:
        if field == "lap_time" and distance == 0 and distances[0] <= .003 and points[0][field] <= .25:
            return 0
        return None
    if index == len(points):
        return points[-1][field] if abs(distances[-1] - distance) < .000001 else None
    left, right = points[index - 1], points[index]
    if right["distance"] - left["distance"] > .025 or right["lap_time"] - left["lap_time"] > .75:
        return None
    span = right["distance"] - left["distance"]
    return left[field] if span == 0 else left[field] + (distance - left["distance"]) / span * (right[field] - left[field])


def compare_zone(reference, points, zone):
    entry, exit = _at(points, zone.start), _at(points, zone.end)
    if entry is None or exit is None:
        return None
    selected = [point for point in points if zone.start <= point["distance"] <= zone.end]
    baseline = [point for point in reference.points if zone.start <= point["distance"] <= zone.end]
    if not selected or not baseline:
        return None
    if any(affected(point) for point in selected + baseline):
        return None
    delta = (exit - entry) - (reference.time_at(zone.end) - reference.time_at(zone.start))
    def pickup(segment):
        minimum = min(segment, key=lambda point: point["speed"])["distance"]
        return next((point["distance"] for point in segment if point["throttle"] >= .5 and point["distance"] > minimum), None)
    throttle, ref_throttle = pickup(selected), pickup(baseline)
    own_exit, ref_exit = _at(points, zone.end, "speed"), _at(reference.points, zone.end, "speed")
    own_entry, ref_entry = _at(points, zone.start, "speed"), _at(reference.points, zone.start, "speed")
    return {"zone": zone.number, "start": zone.start, "end": zone.end, "delta": delta,
            "entry_speed": own_entry, "exit_speed": own_exit,
            "entry_difference": own_entry - ref_entry if own_entry is not None and ref_entry is not None else None,
            "minimum_speed": min(point["speed"] for point in selected),
            "reference_minimum": min(point["speed"] for point in baseline),
            "exit_difference": own_exit - ref_exit if own_exit is not None and ref_exit is not None else None,
            "late_throttle": throttle is not None and ref_throttle is not None and throttle - ref_throttle > .002}


def lap_analysis(reference, lap, points):
    curve = ReferenceLap.build({**lap, "track_length": reference.track_length}, points)
    if curve is None:
        return None
    # The game's official last-lap clock supplies the finish-line endpoint.
    finish = {**points[-1], "distance": 1.0, "lap_time": lap["lap_time"]}
    selected = points + [finish]
    zones = [result for zone in learn_zones(reference) if (result := compare_zone(reference, selected, zone))]
    own, baseline = sector_times(points, lap["lap_time"]), sector_times(reference.points, reference.lap_time)
    sectors = [{"sector": sector, "time": own[sector], "reference": baseline[sector],
                "delta": own[sector] - baseline[sector] if own[sector] and baseline[sector]
                    and not any(point.get("sector") == sector and affected(point) for point in points + reference.points) else None}
               for sector in (1, 2, 3)]
    return {"sectors": sectors, "zones": zones}


def context_text(info):
    if info is None:
        return "ACC · collecting race context"
    parts = []
    if info.race_position:
        parts.append(f"P{info.race_position}")
    if info.gap_ahead is not None:
        parts.append(f"Ahead {info.gap_ahead:.1f}s")
    if info.gap_behind is not None:
        parts.append(f"Behind {info.gap_behind:.1f}s")
    fuel_laps = info.fuel_laps
    if fuel_laps is None and info.fuel is not None and info.fuel_per_lap:
        fuel_laps = info.fuel / info.fuel_per_lap
    if fuel_laps is not None:
        parts.append(f"Fuel ~{fuel_laps:.1f} laps")
    elif info.fuel is not None:
        parts.append(f"Fuel {info.fuel:.1f} L")
    if info.mandatory_pits is not None:
        parts.append(f"Pit stops left {info.mandatory_pits}")
    if info.nearest_car is not None and info.nearest_car < 25:
        parts.append(f"Traffic {info.nearest_car:.0f} m")
    return " · ".join(parts) or "ACC · race context unavailable"
