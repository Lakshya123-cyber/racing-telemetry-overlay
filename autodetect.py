"""Detect supported Windows game processes without opening game processes."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import sys


PROCESS_GAMES = {
    "ac2-win64-shipping.exe": "acc",
    "f1_25.exe": "f125",
    "ams2.exe": "ams2",
    "ams2avx.exe": "ams2",
    "le mans ultimate.exe": "lmu",
}


class ProcessEntry(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
                ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
                ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
                ("executable", W.WCHAR * 260)]


@dataclass(frozen=True)
class Detection:
    running: frozenset[str]
    foreground: str | None = None


def choose_game(detection, current=None, previous=frozenset()):
    """Follow a focused game, then a newly launched game; keep stable on Alt+Tab."""
    running = detection.running
    if detection.foreground in running:
        return detection.foreground
    opened = running - previous
    if opened:
        return sorted(opened)[0]
    if current in running:
        return current
    return sorted(running)[0] if running else None


class GameDetector:
    def __init__(self):
        self.api = self.user = None
        if sys.platform != "win32":
            return
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
        self.api.CreateToolhelp32Snapshot.restype = W.HANDLE
        self.api.Process32FirstW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
        self.api.Process32FirstW.restype = W.BOOL
        self.api.Process32NextW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
        self.api.Process32NextW.restype = W.BOOL
        self.api.CloseHandle.argtypes = [W.HANDLE]
        self.user = C.WinDLL("user32", use_last_error=True)
        self.user.GetForegroundWindow.restype = W.HWND
        self.user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        self.user.GetWindowThreadProcessId.restype = W.DWORD

    def processes(self):
        if self.api is None:
            raise OSError("Automatic game detection requires Windows")
        handle = self.api.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if handle == W.HANDLE(-1).value:
            raise C.WinError(C.get_last_error())
        result = {}
        try:
            entry = ProcessEntry()
            entry.size = C.sizeof(entry)
            available = self.api.Process32FirstW(handle, C.byref(entry))
            while available:
                result[entry.pid] = entry.executable.casefold()
                available = self.api.Process32NextW(handle, C.byref(entry))
            error = C.get_last_error()
            if error not in (0, 18):  # ERROR_NO_MORE_FILES
                raise C.WinError(error)
            return result
        finally:
            self.api.CloseHandle(handle)

    def scan(self):
        processes = self.processes()
        running = frozenset(PROCESS_GAMES[name] for name in processes.values() if name in PROCESS_GAMES)
        pid = W.DWORD()
        self.user.GetWindowThreadProcessId(self.user.GetForegroundWindow(), C.byref(pid))
        foreground = PROCESS_GAMES.get(processes.get(pid.value))
        return Detection(running, foreground)
