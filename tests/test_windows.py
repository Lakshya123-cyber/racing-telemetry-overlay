"""Run separately with QT_QPA_PLATFORM=windows for real native integration."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Overlay
from windows import Hotkeys
from telemetry import Sample


@unittest.skipUnless(sys.platform == "win32", "Windows native API")
class WindowsIntegrationTests(unittest.TestCase):
    def test_stack_does_not_reorder_an_already_topmost_foreground_overlay(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            try:
                window.show()
                self.app.processEvents()
                stack = window.window_stack
                with patch.object(stack.api, "GetForegroundWindow", return_value=int(window.winId())), patch.object(stack.api, "SetWindowPos") as reorder:
                    stack.refresh()
                    reorder.assert_not_called()
            finally:
                window.close()
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "windows":
            raise unittest.SkipTest("Run separately with QT_QPA_PLATFORM=windows")

    def test_native_hotkey_dispatch(self):
        called = []
        hotkeys = Hotkeys({"J": lambda: called.append(True)})
        try:
            self.assertFalse(hotkeys.failed, "Test hotkey Ctrl+Alt+J is already in use")
            kernel = C.WinDLL("kernel32")
            kernel.GetCurrentThreadId.restype = W.DWORD
            api = C.WinDLL("user32")
            api.PostThreadMessageW.argtypes = [W.DWORD, W.UINT, W.WPARAM, W.LPARAM]
            identifier = next(iter(hotkeys.registered))
            self.assertTrue(api.PostThreadMessageW(kernel.GetCurrentThreadId(), 0x312, identifier, 0))
            QTest.qWait(100)
            self.assertEqual(called, [True])
        finally:
            hotkeys.close()

    def test_native_click_through_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            try:
                window.show()
                self.app.processEvents()
                api = C.WinDLL("user32")
                get_style = api.GetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else api.GetWindowLongW
                get_style.argtypes = [W.HWND, C.c_int]
                get_style.restype = C.c_ssize_t
                window.toggle_lock()
                self.assertTrue(window.locked)
                self.assertEqual(get_style(int(window.winId()), -20) & 0x08000020, 0x08000020)
                window.toggle_lock()
                self.assertFalse(get_style(int(window.winId()), -20) & 0x08000020)
            finally:
                window.close()

    def test_auto_hide_and_restore_preserve_lock_position_and_focus(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            try:
                window.show()
                window.timer.stop()
                self.app.processEvents()
                window.toggle_lock()
                self.assertTrue(window.locked)
                position = window.pos()
                api = C.WinDLL("user32")
                api.GetForegroundWindow.restype = W.HWND
                foreground = api.GetForegroundWindow()
                window.demo = False
                window.reader.status = "SESSION ENDED"
                window.sample = None
                window.sync_visibility(time.monotonic())
                self.assertFalse(window.isVisible())
                now = time.monotonic()
                window.reader.status = "LIVE"
                window.sample = Sample(now, 1, 0, 0, 0, 0, 0)
                window.sync_visibility(now)
                self.app.processEvents()
                self.assertTrue(window.isVisible())
                self.assertEqual(window.pos(), position)
                self.assertEqual(api.GetForegroundWindow(), foreground)
                get_style = api.GetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else api.GetWindowLongW
                get_style.argtypes = [W.HWND, C.c_int]
                get_style.restype = C.c_ssize_t
                self.assertEqual(get_style(int(window.winId()), -20) & 0x08000020, 0x08000020)
            finally:
                window.close()

    def test_topmost_recovers_without_changing_focus_or_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Overlay(demo=True, settings_path=Path(directory) / "settings.json")
            try:
                window.show()
                self.app.processEvents()
                api = C.WinDLL("user32")
                get_style = api.GetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else api.GetWindowLongW
                get_style.argtypes = [W.HWND, C.c_int]
                get_style.restype = C.c_ssize_t
                api.GetForegroundWindow.restype = W.HWND
                api.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int,
                                             C.c_int, C.c_int, W.UINT]
                hwnd = int(window.winId())
                window.toggle_lock()
                geometry = window.geometry()
                # Simulate losing the native topmost state after a display change.
                api.SetWindowPos(hwnd, W.HWND(-2), 0, 0, 0, 0, 0x13)
                self.assertFalse(get_style(hwnd, -20) & 8)
                foreground = api.GetForegroundWindow()
                QTest.qWait(650)
                self.assertTrue(get_style(hwnd, -20) & 8)
                self.assertEqual(api.GetForegroundWindow(), foreground)
                self.assertEqual(window.geometry(), geometry)
                self.assertEqual(get_style(hwnd, -20) & 0x08000020, 0x08000020)
            finally:
                window.close()
            self.assertFalse(window.window_stack.timer.isActive())


if __name__ == "__main__":
    unittest.main()
