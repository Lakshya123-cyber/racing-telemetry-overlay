"""Print ABI offsets from the user's SDK headers without copying those headers.

Development check only; the overlay does not parse C++ at runtime.
Usage: python tools/inspect_sdk.py <AMS2 SharedMemory.h> <LMU SDK directory>
"""
import ctypes as C
from pathlib import Path
import re
import sys

TYPES = {"bool": C.c_bool, "char": C.c_char, "signed char": C.c_int8,
         "unsigned char": C.c_uint8, "uint8_t": C.c_uint8,
         "short": C.c_int16, "unsigned short": C.c_uint16,
         "int": C.c_int32, "unsigned int": C.c_uint32,
         "long": C.c_int32, "unsigned long": C.c_uint32,
         "unsigned long long": C.c_uint64, "float": C.c_float,
         "float_t": C.c_float, "double": C.c_double, "HWND": C.c_void_p,
         "IP_VehicleClass": C.c_uint8, "IP_VehicleChampionship": C.c_uint8}
COUNTS = {"STRING_LENGTH_MAX": 64, "STORED_PARTICIPANTS_MAX": 64,
          "VEC_MAX": 3, "TYRE_MAX": 4, "TYRE_COMPOUND_NAME_LENGTH_MAX": 40}


def structure(name, body, pack=4):
    body = re.sub(r"//[^\n]*|/\*.*?\*/", "", body, flags=re.S)
    fields = []
    for declaration in body.split(";"):
        declaration = " ".join(declaration.split()).replace("volatile ", "")
        if not declaration:
            continue
        match = re.fullmatch(r"(.+?)\s+(\*?\w+)\s*((?:\[\s*\w+\s*\]\s*)*)", declaration)
        if not match:
            raise ValueError(declaration)
        kind, field, dimensions = match.groups()
        ctype = C.c_void_p if field.startswith("*") else TYPES[kind]
        for dimension in reversed(re.findall(r"\[\s*(\w+)\s*\]", dimensions)):
            ctype = ctype * (int(dimension) if dimension.isdigit() else COUNTS[dimension])
        fields.append((field.lstrip("*"), ctype))
    result = type(name, (C.Structure,), {"_pack_": pack, "_fields_": fields})
    TYPES[name] = result
    return result


def main():
    ams = Path(sys.argv[1]).read_text(encoding="utf-8-sig")
    for name in ("ParticipantInfo", "SharedMemory"):
        body = re.search(r"typedef struct\s*\{([^{}]+)\}\s*" + name + r"\s*;", ams).group(1)
        struct = structure(name, body)
        print(name, C.sizeof(struct))
        if name == "SharedMemory":
            print({field: getattr(struct, field).offset for field in (
                "mVersion", "mGameState", "mViewedParticipantIndex", "mNumParticipants",
                "mUnfilteredThrottle", "mUnfilteredBrake", "mUnfilteredSteering", "mSpeed", "mSequenceNumber")})
    lmu = (Path(sys.argv[2]) / "InternalsPlugin.hpp").read_text(encoding="utf-8-sig")
    TYPES["TelemVect3"] = C.c_double * 3
    for name in ("TelemWheelV01", "TelemInfoV01", "VehicleScoringInfoV01", "ScoringInfoV01", "ApplicationStateV01"):
        body = re.search(r"struct " + name + r"\s*\{([^{}]+)\};", lmu).group(1)
        struct = structure(name, body)
        print(name, C.sizeof(struct), {field: getattr(struct, field).offset for field, _ in struct._fields_
              if field in ("mUnfilteredThrottle", "mUnfilteredBrake", "mUnfilteredSteering", "mElapsedTime",
                           "mLocalVel", "mInRealtime", "mGamePhase", "mOptionsLocation", "mPhysicalSteeringWheelRange")})
    TYPES["SharedMemoryEvent"] = C.c_uint32
    TYPES["size_t"] = C.c_size_t
    COUNTS.update(MAX_PATH=260)
    COUNTS["SME_MAX"] = 16
    text = (Path(sys.argv[2]) / "SharedMemoryInterface.hpp").read_text(encoding="utf-8-sig")
    for name in ("SharedMemoryGeneric", "SharedMemoryPathData", "SharedMemoryScoringData", "SharedMemoryTelemetryData", "SharedMemoryObjectOut"):
        body = re.search(r"struct " + name + r"\s*\{([^{}]+)\};", re.sub(r"//[^\n]*", "", text)).group(1)
        body = body.replace("SharedMemoryEvent::SME_MAX", "SME_MAX")
        struct = structure(name, body, 8)
        print(name, C.sizeof(struct), {field: getattr(struct, field).offset for field, _ in struct._fields_})


if __name__ == "__main__":
    main()
