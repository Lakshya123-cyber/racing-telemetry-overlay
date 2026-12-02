"""Native Windows hotkeys and overlay input behavior."""
import ctypes as C
from ctypes import wintypes as W
import sys

from PySide6.QtCore import QObject, QAbstractNativeEventFilter, QTimer
from PySide6.QtWidgets import QApplication


class OverlayStack(QObject):
    """Restore desktop z-order after a game raises its own topmost window.

    This does not add rendering to an exclusive fullscreen swapchain. Never
    activate either window or change the game's display mode.
    """
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.api = None
        if sys.platform == "win32" and QApplication.platformName() == "windows":
            self.api = C.WinDLL("user32", use_last_error=True)
            self.api.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int,
                                              C.c_int, C.c_int, W.UINT]
            self.api.SetWindowPos.restype = W.BOOL
            self.api.GetForegroundWindow.restype = W.HWND
            self.api.GetWindow.argtypes = [W.HWND, W.UINT]
            self.api.GetWindow.restype = W.HWND
            self.get_style = self.api.GetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else self.api.GetWindowLongW
            self.get_style.argtypes = [W.HWND, C.c_int]
            self.get_style.restype = C.c_ssize_t
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        if self.api:
            self.timer.start()

    def refresh(self):
        if (self.api is None or not self.window.isVisible() or self.window.isMinimized()
                or QApplication.activePopupWidget() or QApplication.activeModalWidget()):
            return
        hwnd = int(self.window.winId())
        if self.get_style(hwnd, -20) & 8:  # WS_EX_TOPMOST
            foreground = self.api.GetForegroundWindow()
            if not foreground or foreground == hwnd:
                return
            above = self.api.GetWindow(foreground, 3)  # GW_HWNDPREV
            for _ in range(128):
                if not above:
                    break
                if above == hwnd:
                    return  # Already above the game; avoid unnecessary restacking.
                above = self.api.GetWindow(above, 3)
        # HWND_TOPMOST; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE |
        # SWP_NOOWNERZORDER. In particular, never call SetForegroundWindow.
        self.api.SetWindowPos(hwnd, W.HWND(-1),
                              0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x200)

    def close(self):
        self.timer.stop()


def set_click_through(hwnd: int, enabled: bool):
    if sys.platform != "win32":
        return
    api = C.WinDLL("user32", use_last_error=True)
    get_long = api.GetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else api.GetWindowLongW
    set_long = api.SetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else api.SetWindowLongW
    get_long.argtypes = [W.HWND, C.c_int]
    get_long.restype = C.c_ssize_t
    set_long.argtypes = [W.HWND, C.c_int, C.c_ssize_t]
    set_long.restype = C.c_ssize_t
    api.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
    api.SetWindowPos.restype = W.BOOL
    style = get_long(hwnd, -20)
    flags = 0x20 | 0x08000000  # WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
    set_long(hwnd, -20, style | flags if enabled else style & ~flags)
    api.SetWindowPos(hwnd, W.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x20)


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callbacks):
        super().__init__()
        self.callbacks = callbacks

    def nativeEventFilter(self, event_type, message):
        msg = W.MSG.from_address(int(message))
        if msg.message == 0x0312:
            callback = self.callbacks.get(int(msg.wParam))
            if callback:
                callback()
                return True, 0
        return False, 0


class Hotkeys(QObject):
    def __init__(self, callbacks: dict[str, object], parent=None):
        super().__init__(parent)
        self.registered = {}
        self.failed = []
        if sys.platform != "win32":
            self.failed = list(callbacks)
            return
        self.api = C.WinDLL("user32", use_last_error=True)
        self.api.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
        self.api.RegisterHotKey.restype = W.BOOL
        self.api.UnregisterHotKey.argtypes = [W.HWND, C.c_int]
        for index, (key, callback) in enumerate(callbacks.items(), 1):
            if self.api.RegisterHotKey(None, index, 0x4003, ord(key)):
                self.registered[index] = callback
            else:
                self.failed.append(key)
        self.filter = HotkeyFilter(self.registered)
        QApplication.instance().installNativeEventFilter(self.filter)

    def close(self):
        if hasattr(self, "filter"):
            QApplication.instance().removeNativeEventFilter(self.filter)
        for identifier in self.registered:
            self.api.UnregisterHotKey(None, identifier)
        self.registered.clear()
