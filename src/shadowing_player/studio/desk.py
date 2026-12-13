"""Offline study history and the home workspace."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import sqlite3
import time

from PySide6.QtCore import Qt, QRectF, Signal, QSize
from PySide6.QtGui import QPainter, QPen, QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
    QInputDialog,
    QProgressBar,
)

from .coast import Headland, cover_art
from .theme import colors, icon
from .transcript_view import clock


class Journal:
    """Count elapsed playback time, independent of seeks and playback rate."""

    def __init__(self, library):
        self.library = library
        self.started = None
        self.unsaved = 0
        with library.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS study_recent(
                    path TEXT PRIMARY KEY COLLATE NOCASE, list_id INTEGER, position INTEGER,
                    duration INTEGER, touched INTEGER, modified INTEGER);
                CREATE TABLE IF NOT EXISTS study_daily(
                    day TEXT PRIMARY KEY, elapsed INTEGER NOT NULL);
            """)

    def playing(self, playing):
        now = time.monotonic()
        if self.started is not None:
            self.unsaved += round(1000 * (now - self.started))
        self.started = now if playing else None

    def checkpoint(self, path, list_id, position, duration):
        self.playing(self.started is not None)
        try:
            with self.library.connection() as db:
                if path is not None and duration > 0:
                    try:
                        modified = path.stat().st_mtime_ns
                    except OSError:
                        modified = 0
                    db.execute(
                        "INSERT OR REPLACE INTO study_recent VALUES(?,?,?,?,?,?)",
                        (str(path), list_id, position, duration, time.time_ns(), modified),
                    )
                if self.unsaved:
                    db.execute(
                        """INSERT INTO study_daily VALUES(?,?)
                        ON CONFLICT(day) DO UPDATE SET elapsed = elapsed + excluded.elapsed""",
                        (date.today().isoformat(), self.unsaved),
                    )
            self.unsaved = 0
        except sqlite3.Error:
            # Keep the outstanding listening time for the next checkpoint.
            pass

    def week(self):
        today = date.today()
        days = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
        with self.library.connection() as db:
            durations = dict(db.execute("SELECT day,elapsed FROM study_daily WHERE day>=?", (days[0],)))
        return [durations.get(key, 0) for key in days]

    def recent(self):
        with self.library.connection() as db:
            return [
                (Path(path), list_id, pos, duration, stamp)
                for path, list_id, pos, duration, stamp in db.execute(
                    "SELECT path,list_id,position,duration,modified FROM study_recent ORDER BY touched DESC LIMIT 40"
                )
            ]

    def remove(self, path):
        with self.library.connection() as db:
            db.execute("DELETE FROM study_recent WHERE path=?", (str(path),))


def text(value, style=""):
    lbl = QLabel(value)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    lbl.setObjectName(style)
    return lbl


def tool(title, name, handler, style="quiet"):
    btn = QPushButton(title)
    btn.setObjectName(style)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if name:
        btn.setProperty("iconName", name)
        btn.setIcon(icon(name))
        btn.setIconSize(QSize(18, 18))
    btn.clicked.connect(handler)
    return btn


def sheet():
    frame = QFrame()
    frame.setObjectName("sheet")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(21, 17, 21, 16)
    layout.setSpacing(10)
    return frame, layout


class ClipLabel(QLabel):
    def __init__(self, value="", style=""):
        super().__init__(value)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName(style)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(self.palette().windowText().color())
        value = self.fontMetrics().elidedText(
            " ".join(self.text().split()), Qt.TextElideMode.ElideRight, self.width()
        )
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, value)


class WeekChart(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(91)
        self.values = [0] * 7
        self.goal = 15
        self.setMouseTracking(True)

    def paintEvent(self, event):
        c = colors(self)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        step = self.width() / 7
        limit = max(*self.values, self.goal * 60000)
        for i, duration in enumerate(self.values):
            x = step * (i + 0.5)
            h = 59 * duration / limit
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c.base))
            p.drawRoundedRect(QRectF(x - 7, 3, 14, 59), 6, 6)
            p.setBrush(QColor(c.accent if i == 6 else "#66bcae"))
            if h:
                h = max(h, 5)
                p.drawRoundedRect(QRectF(x - 7, 62 - h, 14, h), 5, 5)
            p.setPen(QColor(c.accent if i == 6 else c.muted))
            weekday = "一二三四五六日"[(date.today().weekday() + i - 6) % 7]
            p.drawText(
                QRectF(x - step / 2, 68, step, 21), Qt.AlignmentFlag.AlignCenter, weekday if i != 6 else "今"
            )

    def mouseMoveEvent(self, event):
        day = max(0, min(6, int(7 * event.position().x() / max(self.width(), 1))))
        self.setToolTip(f"{date.today() - timedelta(days=6 - day)}  ·  {clock(self.values[day])}")


class GoalRing(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(72, 72)
        self.percent = 0

    def paintEvent(self, event):
        p = QPainter(self)
        c = colors(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for color, amount in [(c.soft, 100), (c.accent, self.percent)]:
            p.setPen(QPen(QColor(color), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if amount:
                p.drawArc(6, 6, 60, 60, 90 * 16, -round(amount * 57.6))
        p.setPen(QColor(c.accent))
        font = p.font()
        font.setBold(True)
        font.setPixelSize(15)
        p.setFont(font)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, f"{self.percent}%")


class Desk(QScrollArea):
    open_requested = Signal(object, object, int)
    import_requested = Signal()
    speech_requested = Signal()
    manage = Signal()
    review = Signal()

    def __init__(self, journal):
        super().__init__()
        self.journal = journal
        self.resume = None
        self.rows = []
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        content.setAutoFillBackground(False)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 3)
        layout.setSpacing(18)
        self.hero = Headland()
        hero = QVBoxLayout(self.hero)
        hero.setContentsMargins(32, 20, 0, 20)
        hero.setSpacing(7)
        hero.addStretch()
        self.kicker = text("", "eyebrow")
        hero.addWidget(self.kicker)
        self.title = ClipLabel()
        self.title.setStyleSheet("font-size:27px;font-weight:700")
        self.title.setMinimumHeight(42)
        hero.addWidget(self.title)
        self.summary = text("", "muted")
        hero.addWidget(self.summary)
        hero.addSpacing(8)
        line = QHBoxLayout()
        self.start = tool("导入媒体", "folder", self._start, "begin")
        self.start.setMinimumSize(122, 38)
        line.addWidget(self.start)
        self.write = tool("从文字生成", "bars", self._secondary, "flat")
        line.addWidget(self.write)
        line.addStretch()
        hero.addLayout(line)
        hero.addStretch()
        layout.addWidget(self.hero)

        lower = QHBoxLayout()
        lower.setSpacing(18)
        recent, col = sheet()
        row = QHBoxLayout()
        self.recent_title = text("最近学习", "section")
        row.addWidget(self.recent_title)
        row.addStretch()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("查找素材")
        self.search.setMaximumWidth(145)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search)
        col.addLayout(row)
        self.list = QVBoxLayout()
        self.list.setSpacing(1)
        col.addLayout(self.list)
        self.empty = text("拖入本地音频或视频，即可开始精听。", "muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setMinimumHeight(125)
        self.empty.setStyleSheet("border:1px dashed #89b9b0;border-radius:12px;padding:10px;")
        col.addWidget(self.empty, 1)
        col.addStretch(1)
        self.more = tool("查看播放列表", "queue", self.manage.emit)
        col.addWidget(self.more)
        lower.addWidget(recent, 7)
        stats, col = sheet()
        heading = QHBoxLayout()
        heading.addWidget(text("今日目标", "section"))
        heading.addStretch()
        edit = tool("", "tune", self._set_goal)
        edit.setToolTip("设置每日听力时长")
        edit.setAccessibleName("设置每日听力时长")
        heading.addWidget(edit)
        col.addLayout(heading)
        goal = QHBoxLayout()
        goal.setSpacing(15)
        self.ring = GoalRing()
        goal.addWidget(self.ring)
        metric = QVBoxLayout()
        self.duration = text("", "title")
        self.description = text("", "minor")
        metric.addWidget(self.duration)
        metric.addWidget(self.description)
        goal.addLayout(metric)
        goal.addStretch()
        col.addLayout(goal)
        col.addSpacing(6)
        divider = QFrame()
        divider.setObjectName("rule")
        divider.setFixedHeight(1)
        col.addWidget(divider)
        weekly = QHBoxLayout()
        weekly.addWidget(text("近七天", "muted"))
        weekly.addStretch()
        self.weekly = text("", "minor")
        weekly.addWidget(self.weekly)
        col.addLayout(weekly)
        self.chart = WeekChart()
        col.addWidget(self.chart)
        col.addStretch()
        self.review_button = tool("生词复习", "book", self.review.emit, "")
        col.addWidget(self.review_button)
        stats.setMinimumWidth(240)
        lower.addWidget(stats, 3)
        layout.addLayout(lower, 1)

    def _set_goal(self):
        minutes, ok = QInputDialog.getInt(self, "每日目标", "每天听多少分钟？", self.chart.goal, 1, 360)
        if ok:
            self.journal.library.set_preference("goal_minutes", str(minutes))
            self.update_stats()

    def update_stats(self):
        values = self.journal.week()
        goal = int(self.journal.library.preference("goal_minutes", "15"))
        self.ring.percent = min(100, values[-1] * 100 // (60000 * goal))
        self.chart.goal, self.chart.values = goal, values
        self.duration.setText(clock(values[-1]))
        self.description.setText(f"已听时长  /  {goal} 分钟")
        self.weekly.setText(f"累计 {sum(values) // 60000} 分钟")
        self.chart.update()
        self.ring.update()

    def refresh(self, playlist, paths, entries):
        self.update_stats()
        self.review_button.setText(f"生词本   ·   {len(entries)} 词")
        recent = self.journal.recent()
        self.resume = recent[0] if recent else None
        self.recent_title.setText("最近学习" if recent else "当前列表")
        self.kicker.setText("CONTINUE LISTENING" if recent else "LISTEN  /  READ  /  PRACTICE")
        self.title.setText(recent[0][0].stem if recent else "开始今天的精听")
        self.title.setToolTip(self.title.text())
        if recent:
            _, _, pos, end, _ = recent[0]
            self.summary.setText(f"上次听到  {clock(pos)}   /   {clock(end)}")
            self.start.setText("继续学习" if self._position(pos, end) else "重新播放")
            name = "play"
            self.write.setText(" 从头开始")
            self.write.setProperty("iconName", "replay")
        else:
            self.summary.setText("导入音视频，跟着逐词字幕听、读、写。")
            self.start.setText("导入媒体")
            name = "folder"
            self.write.setText(" 从文字生成")
            self.write.setProperty("iconName", "bars")
        self.write.setIcon(icon(self.write.property("iconName"), colors(self).ink))
        self.start.setProperty("iconName", name)
        self.start.setIcon(icon(name, "#ffffff"))
        self.rows = list(recent)
        known = {r[0] for r in recent}
        self.rows.extend((path, playlist, 0, 0, 0) for path in paths if path not in known)
        self.search.setVisible(len(self.rows) > 1)
        self._filter()

    @staticmethod
    def _position(position, duration):
        return 0 if duration - position < 1000 else position

    def _start(self):
        if self.resume:
            self._open(self.resume)
        else:
            self.import_requested.emit()

    def _secondary(self):
        if self.resume:
            self.open_requested.emit(self.resume[0], self.resume[1], 0)
        else:
            self.speech_requested.emit()

    def _open(self, record):
        path, list_id, pos, end, modified = record
        try:
            if modified and path.stat().st_mtime_ns != modified:
                pos = 0
        except OSError:
            pos = 0
        self.open_requested.emit(path, list_id, self._position(pos, end))

    def _filter(self):
        while self.list.count():
            item = self.list.takeAt(0).widget()
            item.hide()
            item.deleteLater()
        query = self.search.text().strip().casefold()
        found = [r for r in self.rows if query in r[0].name.casefold()]
        self.empty.setVisible(not found)
        if not found:
            self.empty.setText("没有匹配的素材" if query else "拖入音频或视频\n\n支持 MP3、WAV、MP4 等本地文件")
        for i, record in enumerate(found[:4]):
            path, _, pos, end, _ = record
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 8, 0, 8)
            line.setSpacing(12)
            artwork = QLabel()
            artwork.setPixmap(cover_art(i))
            line.addWidget(artwork)
            details = QVBoxLayout()
            details.setSpacing(2)
            title = ClipLabel(path.stem)
            title.setStyleSheet("font-size:14px;font-weight:600")
            title.setToolTip(str(path))
            details.addWidget(title)
            info = path.suffix[1:].upper()
            if end:
                info += f"    {clock(pos)}  /  {clock(end)}"
            details.addWidget(text(info, "minor"))
            line.addLayout(details, 1)
            if end:
                meter = QProgressBar()
                meter.setValue(min(100, round(pos * 100 / end)))
                meter.setTextVisible(False)
                meter.setFixedSize(65, 4)
                line.addWidget(meter)
            elif self.resume:
                line.addWidget(text("未播放", "minor"))
            play = tool("", "play", lambda checked=False, r=record: self._open(r))
            play.setIcon(icon("play", colors(self).accent))
            play.setAccessibleName("播放 " + path.stem)
            line.addWidget(play)
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.mouseReleaseEvent = lambda e, rec=record: (
                self._open(rec) if e.button() == Qt.MouseButton.LeftButton else None
            )
            self.list.addWidget(row)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.hero.setFixedHeight(max(201, min(278, int(self.viewport().height() * 0.37))))
        self.title.setFixedWidth(max(220, int(self.viewport().width() * 0.5)))
