import struct
import unittest

from games import AMS2Reader, F125Reader, LMUReader
from raceflags import FlagBanner, acc_flag, ams_flag
from telemetry import DemoReader, Graphics
from test_games import ams_frame, f1_packet, lmu_frame


class FlagTests(unittest.TestCase):
    def test_acc_player_global_flags_and_priority(self):
        graphics = Graphics()
        for code, expected in ((0, None), (1, "blue"), (2, "yellow"), (5, "checkered"), (7, "green")):
            graphics.flag = code
            self.assertEqual(acc_flag(graphics), expected)
        graphics.global_red = 1
        self.assertEqual(acc_flag(graphics), "red")
        graphics.global_red = 0
        graphics.flag = 0
        graphics.sector_yellow[1] = 1
        self.assertEqual(acc_flag(graphics), "yellow")
        self.assertEqual(Graphics.global_yellow.offset, 1500)
        self.assertEqual(Graphics.global_green.offset, 1520)
        self.assertEqual(Graphics.global_checkered.offset, 1524)
        self.assertEqual(Graphics.global_red.offset, 1528)

    def test_ams_maps_sdk_flags(self):
        reader = AMS2Reader()
        for code, expected in ((0, None), (1, "green"), (2, "blue"), (5, "red"),
                               (6, "yellow"), (7, "yellow"), (11, "checkered"), (99, None)):
            data = bytearray(ams_frame())
            struct.pack_into("<I", data, 6800, code)
            reader.parse(data, 10)
            self.assertEqual(reader.flag, expected)
            self.assertEqual(reader.flag_time, 10)
        reader.close()
        self.assertIsNone(reader.flag)

    def test_lmu_player_and_session_flags(self):
        reader = LMUReader()
        self.assertEqual(reader.parse(lmu_frame(), 10)[1].game, "lmu")
        self.assertEqual(reader.flag, "green")
        data = bytearray(lmu_frame())
        data[1632 + 560 + 504] = 6
        reader.parse(data, 10)
        self.assertEqual(reader.flag, "blue")
        data[1632 + 560 + 504] = 0
        data[1632 + 560 + 505] = 1
        reader.parse(data, 10)
        self.assertEqual(reader.flag, "yellow")
        reader.parse(lmu_frame(phase=7), 11)
        self.assertEqual(reader.flag, "red")
        reader.parse(lmu_frame(finish=1), 12)
        self.assertEqual(reader.flag, "checkered")
        reader.parse(lmu_frame(finish=2, phase=8), 13)
        self.assertIsNone(reader.flag)  # DNF is not a chequered finish.

    def test_f1_player_status_flags_events_restart_and_expiry(self):
        reader = F125Reader()
        for code, expected in ((1, "green"), (2, "blue"), (3, "yellow"), (0, None), (-1, None)):
            packet = f1_packet(kind=7)
            struct.pack_into("<b", packet, 29 + 4 * 55 + 28, code)
            reader.consume(packet, 10)
            self.assertEqual(reader.flag, expected)
        for event, expected in ((b"RDFL", "red"), (b"LGOT", "green"), (b"CHQF", "checkered")):
            packet = f1_packet(kind=3)
            packet[29:33] = event
            reader.consume(packet, 11)
            self.assertEqual(reader.flag, expected)
        reader.update_flag(13)
        self.assertIsNone(reader.flag)
        reader.consume(f1_packet(session=456), 14)
        self.assertIsNone(reader.flag)
        self.assertFalse(reader.red_flag)
        self.assertFalse(reader.checkered)

    def test_finish_notice_is_brief_not_extended_by_repeated_flags(self):
        banner = FlagBanner()
        banner.update("green", 10, "LIVE", True, 10)
        banner.update("checkered", 10.1, "SESSION ENDED", False, 10.1)
        self.assertTrue(banner.notice_active(10.2))
        banner.update("checkered", 12, "SESSION ENDED", False, 12)
        self.assertFalse(banner.notice_active(13.2))
        banner.update("red", 14, "WAITING FOR SESSION", False, 14)
        self.assertIsNone(banner.flag)
        self.assertFalse(banner.notice_active(14))

    def test_stale_and_replay_flags_clear_and_idle_start_has_no_notice(self):
        banner = FlagBanner()
        banner.update("red", 10, "SESSION ENDED", False, 10)
        self.assertFalse(banner.notice_active(10))
        banner.update("blue", 11, "LIVE", True, 11)
        banner.update("blue", 11, "LIVE", False, 13)
        self.assertIsNone(banner.flag)
        banner.update("yellow", 14, "REPLAY", False, 14)
        self.assertIsNone(banner.flag)
        banner.reset()
        self.assertIsNone(banner.last_live)

    def test_existing_checkered_flag_gets_notice_when_player_finishes(self):
        banner = FlagBanner()
        banner.update("checkered", 10, "LIVE", True, 10)
        banner.update("checkered", 20, "LIVE", True, 20)
        self.assertFalse(banner.notice_active(20))
        banner.update("checkered", 20.1, "SESSION ENDED", False, 20.1)
        self.assertTrue(banner.notice_active(21))
        banner.update("checkered", 24, "SESSION ENDED", False, 24)
        self.assertFalse(banner.notice_active(24))

    def test_demo_previews_all_five_flags_and_clear_state(self):
        reader = DemoReader()
        reader.start = 100
        for index, expected in enumerate(("green", "yellow", "blue", "red", "checkered", None)):
            reader.poll(100 + index * 4)
            self.assertEqual(reader.flag, expected)


if __name__ == "__main__":
    unittest.main()
