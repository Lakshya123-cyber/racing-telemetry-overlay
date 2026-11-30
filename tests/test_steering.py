from pathlib import Path
import socket
import tempfile
import unittest

import cbor2

from steering import MozaRangeReader, SteeringRange, decode_range, discover_port


def reply(maximum, limit=540):
    return cbor2.dumps({"Head": {"PacketId": 4, "Version": "1.0.4"},
                        "Payload": {"MotGetSteer_MaximumAngle": maximum,
                                    "MotGetSteer_LimitAngle": limit}})


class SteeringTests(unittest.TestCase):
    def test_reads_maximum_scale_independently_of_soft_stop(self):
        self.assertEqual(decode_range(reply(900, 540)), 900)
        self.assertEqual(decode_range(reply(320)), 320)
        self.assertEqual(decode_range(reply(540)), 540)

    def test_rejects_malformed_and_invalid_ranges(self):
        for value in (None, True, 0, -320, 9000, "540", 540.5):
            self.assertIsNone(decode_range(reply(value)))
        for data in (b"", b"not cbor", cbor2.dumps([]), cbor2.dumps({"Payload": []}),
                     cbor2.dumps({"Head": {"PacketId": 3}, "Payload": {"MotGetSteer_MaximumAngle": 540}}),
                     b"x" * 4097):
            self.assertIsNone(decode_range(data))

    def test_settings_port_discovery_and_invalid_port_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.ini"
            path.write_text("[Application]\nudpPort=40299\n")
            self.assertEqual(discover_port([path]), 40299)
            for value in ("invalid", "0", "-1", "65536"):
                path.write_text(f"[Application]\nudpPort={value}\n")
                self.assertEqual(discover_port([path]), 40288)

    def test_real_udp_reads_live_changes_and_expires_stale_value(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(("127.0.0.1", 0))
        server.settimeout(.5)
        reader = MozaRangeReader(port=server.getsockname()[1])
        try:
            self.assertIsNone(reader.poll(10))
            raw, address = server.recvfrom(4096)
            request = cbor2.loads(raw)
            self.assertEqual(request["Head"]["PacketId"], 4)  # Read only.
            self.assertEqual(request["Head"]["ReplyPort"], address[1])
            self.assertTrue(all(name.startswith("MotGet") for name in request["Payload"]))
            server.sendto(reply(540), address)
            self.assertEqual(reader.poll(10.1), 540)
            reader.poll(11.1)
            raw, address = server.recvfrom(4096)
            self.assertEqual(cbor2.loads(raw)["Head"]["PacketId"], 4)
            server.sendto(reply(320), address)
            self.assertEqual(reader.poll(11.2), 320)
            self.assertIsNone(reader.poll(15))
        finally:
            reader.close()
            server.close()
        self.assertIsNone(reader.socket)

    def test_game_switch_drops_cached_range_and_manual_mode_uses_saved_fallback(self):
        class Reader:
            value = None
            resets = 0
            def reset(self):
                self.value = None
                self.resets += 1
            def poll(self, now):
                return self.value
            def close(self):
                pass
        settings = {"rotation": 540, "rotation_by_game": {"lmu": 720}, "moza_sync": True}
        reader = Reader()
        controller = SteeringRange(settings, reader)
        controller.poll(10, "acc")
        reader.value = 540
        controller.poll(11, "acc")
        self.assertEqual(controller.current("acc"), 540)
        self.assertEqual(controller.source("acc"), "MOZA Pit House")
        controller.poll(12, "f125")
        self.assertEqual(controller.current("f125"), 320)
        self.assertEqual(controller.source("f125"), "game fallback")
        reader.value = 360
        controller.poll(13, "f125")
        self.assertEqual(controller.current("f125"), 360)
        settings["moza_sync"] = False
        controller.poll(14, "f125", enabled=False)
        self.assertEqual(controller.current("f125"), 320)
        self.assertEqual(controller.current("lmu"), 720)
        self.assertEqual(controller.source("f125"), "manual")


if __name__ == "__main__":
    unittest.main()
