"""Desktop session reports and interactive lap comparison, drawn with Qt."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QMainWindow, QPushButton, QScrollArea,
                               QTabWidget, QTableWidget, QTableWidgetItem,
                               QToolTip, QVBoxLayout, QWidget)

from analysis import comparison_insight, lap_text
from games import GAME_NAMES
from references import REFERENCE_MODES, load_reference
from acc_engineering import lap_analysis, context_text
from telemetry import SessionInfo

GREEN, BLUE = QColor("#35df8b"), QColor("#72a2ff")
STYLE = """
QMainWindow, QWidget#reportRoot, QWidget#reportPage { background: #10151c; color: #e7edf5; }
QWidget { color: #e7edf5; font-family: 'Segoe UI'; font-size: 13px; }
QLabel[muted=true] { color: #93a1b3; }
QFrame[card=true] { background: #1c232d; border-radius: 12px; }
QTabWidget::pane { border: 0; }
QTabBar::tab { background: transparent; padding: 12px 18px; color: #a9b5c5; }
QTabBar::tab:selected { color: #35df8b; border-bottom: 2px solid #35df8b; }
QPushButton, QComboBox, QSpinBox { background: #26313e; padding: 8px 12px; border: 1px solid #354354; border-radius: 6px; }
QPushButton:hover { background: #344356; }
QPushButton:disabled { color: #788493; }
QComboBox QAbstractItemView { background: #26313e; selection-background-color: #3a526c; }
QTableWidget { background: #1c232d; alternate-background-color: #202a35; gridline-color: #303b48; border: 0; }
QHeaderView::section { background: #25303c; color: #aebccd; border: 0; padding: 8px; }
QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { background: #10151c; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #3a4859; min-height: 28px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QCheckBox { spacing: 10px; padding: 8px 0; }
QCheckBox::indicator { width: 18px; height: 18px; }
QToolTip { background: #273443; color: #e7edf5; border: 1px solid #58708a; padding: 6px; }
"""


def text(value="", size=None, bold=False, muted=False):
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if size:
        font = label.font()
        font.setPixelSize(size)
        font.setBold(bold)
        label.setFont(font)
        label.setStyleSheet(f"font-size: {size}px; font-weight: {'600' if bold else '400'};")
    label.setProperty("muted", muted)
    return label


def card():
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 14, 18, 16)
    layout.setSpacing(8)
    return frame, layout


def table(columns):
    widget = QTableWidget(0, len(columns))
    widget.setHorizontalHeaderLabels(columns)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    widget.verticalHeader().hide()
    widget.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    widget.setAlternatingRowColors(True)
    return widget


class LapPlot(QWidget):
    CHANNELS = {"throttle": "Throttle (%)", "brake": "Brake (%)", "steering": "Steering (%)", "speed": "Speed (km/h)"}

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(260)
        self.setMouseTracking(True)
        self.reference = self.selected = []
        self.channel = "throttle"
        self.force_time = False
        self.reference_label = "Reference lap"
        self.selected_label = "Selected lap"
        self.hover = None

    def set_data(self, reference, selected, channel, force_time=False):
        self.reference, self.selected = reference, selected
        self.channel = channel
        self.force_time = force_time
        combined = reference + selected
        self.distance_axis = bool(combined) and not force_time and all(p["distance"] is not None for p in combined)
        self.lap_clock = bool(combined) and all(p["lap_time"] is not None for p in combined)
        self.lines = []
        for points, color, name in ((reference, GREEN, self.reference_label), (selected, BLUE, self.selected_label)):
            start = points[0]["elapsed"] if points else 0
            line = []
            step = max(1, math.ceil(len(points) / 1600))
            previous, break_before = None, True
            for index, point in enumerate(points):
                if previous is not None and point["elapsed"] - previous > .75:
                    break_before = True
                previous = point["elapsed"]
                if index % step and index != len(points) - 1:
                    continue
                x = point["distance"] if self.distance_axis else point["lap_time"] if self.lap_clock and not force_time else point["elapsed"] - start
                y = point[channel] * 100 if channel != "speed" else point[channel]
                line.append((x, y, point["elapsed"], break_before))
                break_before = False
            self.lines.append((line, color, name))
        self.xmax = 1 if self.distance_axis else max([p[0] for line, _, _ in self.lines for p in line] + [1])
        self.ymin = -100 if channel == "steering" else 0
        self.ymax = max(50, math.ceil(max([p[1] for line, _, _ in self.lines for p in line] + [0]) / 50) * 50) if channel == "speed" else 100
        self.hover = None
        self.update()

    def plot_rect(self):
        return QRectF(54, 42, max(1, self.width() - 74), max(1, self.height() - 88))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(QFont("Segoe UI", 9))
        rect = self.plot_rect()
        painter.setPen(QColor("#aebccc"))
        painter.drawText(QRectF(8, 8, self.width() - 16, 22), self.CHANNELS[self.channel])
        if not hasattr(self, "lines") or not any(line for line, _, _ in self.lines):
            painter.setPen(QColor("#93a1b3"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Record a driving session to compare telemetry.")
            return
        for i in range(5):
            y = rect.top() + i * rect.height() / 4
            painter.setPen(QPen(QColor("#33404e"), 1))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(QColor("#93a1b3"))
            value = self.ymax - i * (self.ymax - self.ymin) / 4
            painter.drawText(QRectF(0, y - 9, 44, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{value:.0f}")
            x = rect.left() + i * rect.width() / 4
            axis = f"{i * 25}%" if self.distance_axis else f"{self.xmax * i / 4:.1f}"
            painter.drawText(QRectF(x - 25, rect.bottom() + 6, 50, 20), Qt.AlignmentFlag.AlignCenter, axis)
        painter.save()
        painter.setClipRect(rect.adjusted(-2, -2, 2, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for line, color, _ in self.lines:
            path = QPainterPath()
            for x, y, elapsed, break_before in line:
                position = QPointF(rect.left() + x / self.xmax * rect.width(),
                                   rect.bottom() - (y - self.ymin) / (self.ymax - self.ymin) * rect.height())
                if break_before:
                    path.moveTo(position)
                else:
                    path.lineTo(position)
            painter.setPen(QPen(color, 2.5))
            painter.drawPath(path)
        if self.hover is not None:
            painter.setPen(QPen(QColor("#8294a8"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(self.hover, rect.top()), QPointF(self.hover, rect.bottom()))
        painter.restore()
        painter.setPen(QColor("#93a1b3"))
        title = "Lap distance" if self.distance_axis else "Lap time (s)" if self.lap_clock and not self.force_time else "Captured time (s)"
        painter.drawText(QRectF(54, self.height() - 22, rect.width(), 18), Qt.AlignmentFlag.AlignCenter, title)

    def mouseMoveEvent(self, event):
        rect = self.plot_rect()
        if not rect.contains(event.position()) or not hasattr(self, "lines"):
            return
        self.hover = event.position().x()
        x = (self.hover - rect.left()) / rect.width() * self.xmax
        values = []
        for line, _, name in self.lines:
            if line:
                nearest = min(line, key=lambda point: abs(point[0] - x))
                values.append(f"{name}: {nearest[1]:.1f}")
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(values), self)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        QToolTip.hideText()
        self.update()


class ReportWindow(QMainWindow):
    setting_changed = Signal(str, object)

    def __init__(self, store, settings):
        super().__init__()
        self.store, self.settings = store, settings
        self.selected_id = None
        self.report_data = None
        self.setWindowTitle("Racing Telemetry — Performance report")
        self.resize(860, 650)
        self.setMinimumSize(700, 500)
        self.setStyleSheet(STYLE)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#10151c"))
        palette.setColor(QPalette.ColorRole.Base, QColor("#1c232d"))
        palette.setColor(QPalette.ColorRole.Text, QColor("#e7edf5"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#e7edf5"))
        self.setPalette(palette)
        root = QWidget()
        root.setObjectName("reportRoot")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 14, 20, 18)
        header = QHBoxLayout()
        header.addWidget(text("RACING TELEMETRY", 20, True))
        header.addStretch()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(lambda: self.refresh(self.selected_id))
        header.addWidget(refresh)
        close = QPushButton("Back to driving")
        close.clicked.connect(self.hide)
        header.addWidget(close)
        layout.addLayout(header)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.setCentralWidget(root)
        self.build_overview()
        self.build_analysis()
        self.build_history()
        self.build_settings()
        self.refresh()

    def build_overview(self):
        page = QWidget()
        page.setObjectName("reportPage")
        layout = QVBoxLayout(page)
        layout.addWidget(text("Your driving, ready to review", 24, True))
        self.overview_label = text("No sessions recorded yet. Start driving and your session will be captured automatically.", 15, muted=True)
        layout.addWidget(self.overview_label)
        frame, content = card()
        content.addWidget(text("One app, two modes", 18, True))
        content.addWidget(text("During driving: compact telemetry and live lap timing. After driving: lap comparison, measured insights, and session history."))
        self.latest_button = QPushButton("Open latest session report")
        self.latest_button.clicked.connect(self.open_latest)
        content.addWidget(self.latest_button)
        layout.addWidget(frame)
        layout.addWidget(text("Only complete captured laps with valid timing are used for pace and consistency. Partial captures remain available for input review.", muted=True))
        layout.addStretch()
        self.tabs.addTab(page, "Overview")

    def build_analysis(self):
        page = QWidget()
        page.setObjectName("reportPage")
        outer = QVBoxLayout(page)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName("reportPage")
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setSpacing(14)
        layout.addWidget(text("Your session report", 23, True))
        self.session_label = text("Choose a session from History.", 14, muted=True)
        layout.addWidget(self.session_label)
        metrics = QHBoxLayout()
        self.metrics = {}
        for key, title in (("best", "Best lap"), ("valid", "Valid laps"), ("consistency", "Consistency")):
            frame, content = card()
            content.addWidget(text(title, muted=True))
            value = text("—", 25, True)
            content.addWidget(value)
            self.metrics[key] = value
            metrics.addWidget(frame)
        layout.addLayout(metrics)
        frame, content = card()
        content.addWidget(text("Lap comparison", 18, True))
        row = QHBoxLayout()
        self.lap_selector = QComboBox()
        self.lap_selector.currentIndexChanged.connect(self.update_comparison)
        self.channel = QComboBox()
        for key, title in LapPlot.CHANNELS.items():
            self.channel.addItem(title, key)
        self.channel.currentIndexChanged.connect(self.update_comparison)
        row.addWidget(self.lap_selector, 1)
        row.addWidget(self.channel)
        content.addLayout(row)
        self.reference_selector = QComboBox()
        for key, title in REFERENCE_MODES.items():
            self.reference_selector.addItem(title, key)
        self.reference_selector.setCurrentIndex(self.reference_selector.findData(self.settings["reference_mode"]))
        self.reference_selector.currentIndexChanged.connect(self.change_reference)
        content.addWidget(self.reference_selector)
        legend = QHBoxLayout()
        best_label, selected_label = text("● Reference lap"), text("● Selected lap")
        self.reference_label = best_label
        best_label.setWordWrap(False)
        selected_label.setWordWrap(False)
        best_label.setStyleSheet("color: #35df8b")
        selected_label.setStyleSheet("color: #72a2ff")
        legend.addWidget(best_label)
        legend.addWidget(selected_label)
        legend.addStretch()
        content.addLayout(legend)
        self.plot = LapPlot()
        content.addWidget(self.plot)
        self.comparison_label = text("", muted=True)
        content.addWidget(self.comparison_label)
        layout.addWidget(frame)
        self.acc_frame, acc_content = card()
        acc_content.addWidget(text("ACC sector & corner analysis", 18, True))
        self.acc_context = text("", muted=True)
        acc_content.addWidget(self.acc_context)
        self.sector_table = table(["Sector", "Selected", "Reference", "Delta"])
        self.sector_table.setMaximumHeight(145)
        acc_content.addWidget(self.sector_table)
        self.corner_table = table(["Learned zone", "Time Δ", "Entry Δ km/h", "Minimum Δ km/h", "Exit Δ km/h"])
        self.corner_table.setMaximumHeight(220)
        acc_content.addWidget(self.corner_table)
        self.acc_quality = text("", muted=True)
        acc_content.addWidget(self.acc_quality)
        layout.addWidget(self.acc_frame)
        frame, content = card()
        content.addWidget(text("Driving insights", 18, True))
        self.insights = text("Complete a session to generate measured insights.")
        content.addWidget(self.insights)
        self.quality = text("", muted=True)
        content.addWidget(self.quality)
        layout.addWidget(frame)
        self.lap_table = table(["Lap", "Time", "Validity", "Capture"])
        self.lap_table.setMaximumHeight(210)
        self.lap_table.itemSelectionChanged.connect(self.select_table_lap)
        layout.addWidget(self.lap_table)
        self.tabs.addTab(page, "Session analysis")

    def build_history(self):
        page = QWidget()
        page.setObjectName("reportPage")
        layout = QVBoxLayout(page)
        layout.addWidget(text("Session history", 23, True))
        layout.addWidget(text("Sessions are saved on this computer. Demo sessions are marked explicitly.", muted=True))
        self.history = table(["Started (UTC)", "Game", "Track", "Driving time", "Status"])
        self.history.itemDoubleClicked.connect(lambda item: self.open_history())
        layout.addWidget(self.history)
        button = QPushButton("Open selected session")
        button.clicked.connect(self.open_history)
        layout.addWidget(button)
        self.tabs.addTab(page, "History")

    def build_settings(self):
        page = QWidget()
        page.setObjectName("reportPage")
        layout = QVBoxLayout(page)
        layout.addWidget(text("Telemetry & reports", 23, True))
        self.controls = {}
        for key, title in (("auto_capture", "Automatically capture driving sessions"),
                           ("auto_report", "Open the performance report after driving"),
                           ("performance", "Show lap timing and live delta beneath the graphs")):
            checkbox = QCheckBox(title)
            checkbox.setChecked(self.settings[key])
            checkbox.toggled.connect(lambda value, k=key: self.setting_changed.emit(k, value))
            self.controls[key] = checkbox
            layout.addWidget(checkbox)
        row = QHBoxLayout()
        row.addWidget(text("Reference lap"))
        reference = QComboBox()
        for key, title in REFERENCE_MODES.items():
            reference.addItem(title, key)
        reference.setCurrentIndex(reference.findData(self.settings["reference_mode"]))
        reference.currentIndexChanged.connect(lambda: self.setting_changed.emit("reference_mode", reference.currentData()))
        self.controls["reference_mode"] = reference
        row.addWidget(reference, 1)
        layout.addLayout(row)
        self.analysis_status = text("", muted=True)
        layout.addWidget(self.analysis_status)
        layout.addStretch()
        self.tabs.addTab(page, "Settings")

    def sync_settings(self):
        for key, control in self.controls.items():
            control.blockSignals(True)
            if isinstance(control, QCheckBox):
                control.setChecked(self.settings[key])
            elif isinstance(control, QComboBox):
                control.setCurrentIndex(control.findData(self.settings[key]))
            else:
                control.setValue(self.settings[key])
            control.blockSignals(False)
        self.reference_selector.blockSignals(True)
        self.reference_selector.setCurrentIndex(self.reference_selector.findData(self.settings["reference_mode"]))
        self.reference_selector.blockSignals(False)
        self.update_comparison()

    def change_reference(self):
        mode = self.reference_selector.currentData()
        self.setting_changed.emit("reference_mode", mode)
        control = self.controls["reference_mode"]
        control.blockSignals(True)
        control.setCurrentIndex(control.findData(mode))
        control.blockSignals(False)
        self.update_comparison()

    def refresh(self, sid=None):
        sessions = self.store.sessions()
        self.history.setRowCount(len(sessions))
        for index, session in enumerate(sessions):
            seconds = int(session["active_seconds"])
            values = [session["started"].replace("T", " ")[:19], GAME_NAMES[session["game"]],
                      session["track"] or "Unavailable", f"{seconds // 60}:{seconds % 60:02}",
                      ("DEMO · " if session["demo"] else "") + (session["reason"] or "Driving")]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, session["id"])
                self.history.setItem(index, column, item)
        self.latest_button.setEnabled(bool(sessions))
        if sessions:
            latest = sessions[0]
            self.overview_label.setText(f"Latest session: {GAME_NAMES[latest['game']]} · {latest['track'] or 'Track unavailable'}\n{latest['started']}")
            self.load_report(sid or self.selected_id or latest["id"])

    def load_report(self, sid):
        report = self.store.report(sid)
        if report is None:
            return
        self.selected_id, self.report_data = sid, report
        metadata = [GAME_NAMES[report["game"]], report["track"] or "Track unavailable", report["car"] or "Car unavailable"]
        self.session_label.setText(("DEMO · " if report["demo"] else "") + " · ".join(p.replace("_", " ") for p in metadata))
        best = report["best_lap"]
        self.metrics["best"].setText(lap_text(best["lap_time"]) if best else "—")
        self.metrics["valid"].setText(f"{report['game_valid_laps']} / {report['completed_laps']}" if report["completed_laps"] else "—")
        self.metrics["valid"].setToolTip("Game-reported validity for lap completions observed while recording. Partial input captures can still be valid laps; only complete captures qualify for pace analysis.")
        self.metrics["consistency"].setText(f"{report['consistency']:.1f}%" if report["consistency"] is not None else "—")
        self.metrics["consistency"].setToolTip("100 × (1 − standard deviation / mean lap time), from at least three complete, valid, timed laps.")
        self.insights.setText("\n\n".join(report["insights"]))
        duration = int(report["active_seconds"])
        self.quality.setText(f"Driving time {duration // 60}:{duration % 60:02} · {report['sample_count']:,} captured samples · {report['complete_laps']} / {report['completed_laps']} completed laps have full input captures · {report['reason'] or 'In progress'}")
        self.lap_selector.blockSignals(True)
        self.lap_selector.clear()
        for lap in report["laps"]:
            suffix = "partial" if not lap["full"] or not lap["complete"] else "invalid" if lap["valid"] == 0 else "validity unknown" if lap["valid"] is None else "valid"
            self.lap_selector.addItem(f"Lap {lap['number']} · {lap_text(lap['lap_time'])} · {suffix}", lap["number"])
        if not report["laps"]:
            self.lap_selector.addItem("Session inputs · no completed lap capture", None)
        if best:
            comparison = next((lap for lap in report["laps"] if lap["number"] != best["number"]
                               and lap["full"] and lap["complete"] and lap["valid"] == 1), best)
            self.lap_selector.setCurrentIndex(self.lap_selector.findData(comparison["number"]))
        self.lap_selector.blockSignals(False)
        self.lap_table.blockSignals(True)
        self.lap_table.setRowCount(len(report["laps"]))
        for row, lap in enumerate(report["laps"]):
            values = [str(lap["number"]), lap_text(lap["lap_time"]),
                      "Valid" if lap["valid"] == 1 else "Invalid" if lap["valid"] == 0 else "Unknown",
                      "Complete" if lap["full"] and lap["complete"] else "Partial"]
            for column, value in enumerate(values):
                self.lap_table.setItem(row, column, QTableWidgetItem(value))
        self.lap_table.blockSignals(False)
        self.update_comparison()

    def update_comparison(self, *args):
        if not self.report_data:
            return
        report = self.report_data
        self.acc_frame.setVisible(report["game"] == "acc")
        number = self.lap_selector.currentData()
        selected = self.store.points(report["id"], number) if number is not None else self.store.points(report["id"])
        best = report["best_lap"]
        mode = self.reference_selector.currentData()
        saved = load_reference(self.store, report["id"], mode, before_lap=number)
        reference = saved.points if saved else self.store.points(report["id"], best["number"]) if best and mode != "previous_valid" else []
        title = REFERENCE_MODES[mode]
        if report["game"] == "f125" and report["car"] in ("F1", "F2") and mode == "personal_best":
            title = "Session best (F1 car identifier unavailable)"
        self.reference_label.setText(f"● {title} · {lap_text(saved.lap_time)}" if saved else "● Previous valid lap unavailable" if mode == "previous_valid" else "● Session best · distance reference unavailable")
        if number is None:
            reference = []
        self.plot.set_data(reference, selected, self.channel.currentData() or "throttle", force_time=number is None)
        selected_lap = next((lap for lap in report["laps"] if lap["number"] == number), None)
        if report["game"] == "acc":
            context = selected[-1] if selected else None
            names = ("fuel", "fuel_laps", "fuel_per_lap", "race_position", "gap_ahead", "gap_behind", "nearest_car", "mandatory_pits")
            self.acc_context.setText(context_text(SessionInfo(**{name: context.get(name) for name in names})) if context else "Race context unavailable")
            detail = lap_analysis(saved, selected_lap, selected) if saved and selected_lap else None
            self.sector_table.setRowCount(3 if detail else 0)
            self.corner_table.setRowCount(len(detail["zones"]) if detail else 0)
            if detail:
                for row, sector in enumerate(detail["sectors"]):
                    values = [f"S{sector['sector']}", f"{sector['time']:.3f}s" if sector["time"] else "—",
                              f"{sector['reference']:.3f}s" if sector["reference"] else "—",
                              f"{sector['delta']:+.3f}s" if sector["delta"] is not None else "—"]
                    for column, value in enumerate(values):
                        self.sector_table.setItem(row, column, QTableWidgetItem(value))
                for row, zone in enumerate(detail["zones"]):
                    values = [f"{zone['zone']} ({zone['start'] * 100:.0f}–{zone['end'] * 100:.0f}%)", f"{zone['delta']:+.3f}s", f"{zone['entry_difference']:+.1f}" if zone["entry_difference"] is not None else "—",
                              f"{zone['minimum_speed'] - zone['reference_minimum']:+.1f}", f"{zone['exit_difference']:+.1f}" if zone["exit_difference"] is not None else "—"]
                    for column, value in enumerate(values):
                        self.corner_table.setItem(row, column, QTableWidgetItem(value))
            self.acc_quality.setText("Positive time Δ means lost time; positive speed Δ means faster. Zones are learned complexes, not official turns. Traffic/pit-affected zones are omitted. S1/S2 use game splits; S3 is lap minus S1/S2. Missing older fields remain unavailable." if detail else "Complete valid input captures and a reference are needed for zone comparisons. Sector data is available only in new ACC recordings.")
        same_reference = (saved.session_id == report["id"] and saved.number == number) if saved else best and number == best["number"]
        if reference and selected_lap and not same_reference and selected_lap["full"] and selected_lap["complete"] and selected_lap["valid"] == 1:
            self.comparison_label.setText(comparison_insight(reference, selected, report["track_length"]))
        elif reference and same_reference:
            self.comparison_label.setText("Select another complete lap to compare with the reference. Hover over the chart to inspect values.")
        else:
            self.comparison_label.setText("Partial captures can be reviewed, but are excluded from pace recommendations. Distance alignment requires position telemetry.")

    def select_table_lap(self):
        row = self.lap_table.currentRow()
        if self.report_data and 0 <= row < len(self.report_data["laps"]):
            self.lap_selector.setCurrentIndex(self.lap_selector.findData(self.report_data["laps"][row]["number"]))

    def open_latest(self):
        sessions = self.store.sessions()
        if sessions:
            self.load_report(sessions[0]["id"])
            self.tabs.setCurrentIndex(1)

    def open_history(self):
        row = self.history.currentRow()
        if row >= 0 and self.history.item(row, 0):
            self.load_report(self.history.item(row, 0).data(Qt.ItemDataRole.UserRole))
            self.tabs.setCurrentIndex(1)

    def open_session(self, sid=None, tab=1):
        self.refresh(sid)
        self.sync_settings()
        self.tabs.setCurrentIndex(tab)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.hide()
        event.ignore()  # Closing analysis returns to the tray; telemetry stays running.
