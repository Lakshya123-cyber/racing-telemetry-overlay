"""Read the current MOZA Pit House steering scale over its local UDP interface.

Only PacketId 4 (read) is emitted. No wheel settings or FFB are changed.
The protocol is documented at:
https://github.com/giantorth/AZOM/blob/main/docs/protocol/pithouse-udp/README.md
and was verified against the user's live Pit House steering-range response.
"""
from __future__ import annotations

import configparser
import os
from pathlib import Path
import socket

import cbor2


def valid_range(value):
    return type(value) is int and 90 <= value <= 2520


def settings_paths():
    home = Path.home()
    paths = [home / "Documents" / "Moza Pit House" / "settings.ini"]
    if os.environ.get("OneDrive"):
        paths.append(Path(os.environ["OneDrive"]) / "Documents" / "Moza Pit House" / "settings.ini")
    paths.append(Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "MOZA Pit House" / "settings.ini")
    return paths


def discover_port(paths=None):
    for path in settings_paths() if paths is None else paths:
        try:
            config = configparser.ConfigParser(interpolation=None, strict=False)
            with path.open(encoding="utf-8-sig") as file:
                config.read_string(file.read(131072))
            value = config.getint("Application", "udpPort", fallback=0)
            if 1024 <= value <= 65535:
                return value
        except (OSError, ValueError, configparser.Error):
            continue
    return 40288


def decode_range(data):
    if len(data) > 4096:
        return None
    try:
        response = cbor2.loads(data)
    except (ValueError, TypeError, cbor2.CBORDecodeError, RecursionError):
        return None
    if not isinstance(response, dict):
        return None
    head = response.get("Head", {})
    if not isinstance(head, dict) or head.get("PacketId", 4) != 4:
        return None
    payload = response.get("Payload")
    if not isinstance(payload, dict):
        return None
    # MaximumAngle is the input's full steering scale. LimitAngle may be a
    # separate physical soft stop in Pit House's asynchronous mode.
    value = payload.get("MotGetSteer_MaximumAngle")
    return value if valid_range(value) else None


class MozaRangeReader:
    def __init__(self, port=None):
        self.fixed_port = port
        self.port = port or 40288
        self.socket = None
        self.angle = None
        self.last_reply = None
        self.next_request = 0.0
        self.next_port_check = 0.0

    def reset(self):
        if self.socket:
            self.socket.close()
            self.socket = None
        self.angle = self.last_reply = None
        self.next_request = 0.0

    def poll(self, now):
        if self.fixed_port is None and now >= self.next_port_check:
            self.next_port_check = now + 10
            port = discover_port()
            if port != self.port:
                self.reset()
                self.port = port
        if self.last_reply is not None and now - self.last_reply > 3:
            self.angle = None
        try:
            if self.socket is None:
                if now < self.next_request:
                    return self.angle
                self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.socket.bind(("127.0.0.1", 0))
                self.socket.setblocking(False)
            # Bound work per tick and ignore unrelated / malformed replies.
            for _ in range(16):
                try:
                    data, sender = self.socket.recvfrom(4097)
                except BlockingIOError:
                    break
                if sender[0] == "127.0.0.1":
                    angle = decode_range(data)
                    if angle is not None:
                        self.angle = angle
                        self.last_reply = now
            if now >= self.next_request:
                self.next_request = now + 1
                request = {"Head": {"PacketId": 4, "Version": "1.0.4",
                                     "ReplyPort": self.socket.getsockname()[1]},
                           "Payload": ["MotGetSteer_MaximumAngle", "MotGetSteer_LimitAngle"]}
                self.socket.sendto(cbor2.dumps(request), ("127.0.0.1", self.port))
        except OSError:
            self.reset()
            self.next_request = now + 1
        return self.angle

    def close(self):
        self.reset()


class SteeringRange:
    def __init__(self, settings, reader=None):
        self.settings = settings
        self.reader = reader if reader is not None else MozaRangeReader()
        self.game = None
        self.live = None
        self.enabled = False

    def poll(self, now, game, enabled=True):
        enabled = enabled and game is not None
        if game != self.game or enabled != self.enabled:
            self.reader.reset()  # Discard responses from the previous game's profile.
            self.game = game
            self.enabled = enabled
            self.live = None
        if enabled:
            self.live = self.reader.poll(now)

    def fallback(self, game):
        per_game = self.settings.get("rotation_by_game", {})
        if game in per_game:
            return per_game[game]
        # F1 range supplied by the user; other games retain the existing scale.
        return 320 if game == "f125" else self.settings["rotation"]

    def current(self, game):
        return self.live if self.enabled and self.game == game and self.live is not None else self.fallback(game)

    def source(self, game):
        if self.enabled and self.game == game and self.live is not None:
            return "MOZA Pit House"
        return "game fallback" if self.settings.get("moza_sync", True) else "manual"

    def close(self):
        self.reader.close()
