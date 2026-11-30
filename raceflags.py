"""Normalize game flag signals and briefly retain race-end notices."""
FLAGS = frozenset({"red", "blue", "yellow", "green", "checkered"})


def set_flag(reader, flag, now):
    reader.flag = flag if flag in FLAGS else None
    reader.flag_time = now


def acc_flag(graphics):
    if graphics.global_red:
        return "red"
    if graphics.flag == 5 or graphics.global_checkered:
        return "checkered"
    if graphics.flag == 1:
        return "blue"
    if graphics.flag == 2 or graphics.global_yellow or any(graphics.sector_yellow):
        return "yellow"
    if graphics.flag == 7 or graphics.global_green:
        return "green"
    return None


def ams_flag(code):
    return {1: "green", 2: "blue", 5: "red", 6: "yellow", 7: "yellow", 11: "checkered"}.get(code)


def lmu_flag(phase, finish=0, blue=False, yellow=False):
    if phase == 7:
        return "red"
    if finish == 1:
        return "checkered"
    if blue:
        return "blue"
    if yellow or phase == 6:
        return "yellow"
    if phase == 5:
        return "green"
    return None


class FlagBanner:
    def __init__(self):
        self.reset()

    def reset(self):
        self.flag = None
        self.notice_until = 0.0
        self.last_live = None
        self.last_status = None

    def update(self, flag, timestamp, status, live, now):
        recent_live = live or (self.last_live is not None and now - self.last_live <= 1)
        if live:
            self.last_live = now
        if (flag not in FLAGS or timestamp is None or now - timestamp > 1.5
                or status not in ("LIVE", "PAUSED", "SESSION ENDED", "DEMO")):
            flag = None
        transition = self.last_status == "LIVE" and status in ("PAUSED", "SESSION ENDED")
        if flag != self.flag or transition:
            self.notice_until = now + 3 if flag in ("red", "checkered") and recent_live else 0.0
        self.flag = flag
        self.last_status = status

    def notice_active(self, now):
        return self.flag in ("red", "checkered") and now < self.notice_until
