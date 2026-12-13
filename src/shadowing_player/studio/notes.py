"""Local, timestamped listening notes, shared by audio and video."""

from pathlib import Path
import re
import sqlite3

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QTextCharFormat, QColor, QSyntaxHighlighter
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from .desk import text, tool
from .theme import colors
from .transcript_view import clock


STAMP = re.compile(r"\[(?:(\d{1,4}):)?(\d{2,5}):([0-5]\d)\]")


def target_at(line, column):
    for match in STAMP.finditer(line):
        if match.start() <= column < match.end():
            hours, minutes, seconds = match.groups()
            return 1000 * (int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds))
    return None


class Highlight(QSyntaxHighlighter):
    def __init__(self, editor):
        self.editor = editor
        super().__init__(editor.document())

    def highlightBlock(self, line):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(colors(self.editor).accent))
        fmt.setFontUnderline(True)
        for match in STAMP.finditer(line):
            start = len(line[: match.start()].encode("utf-16-le")) // 2
            self.setFormat(start, len(match[0]), fmt)


class Editor(QPlainTextEdit):
    jump = Signal(int)

    def _stamp(self, event):
        cursor = self.cursorForPosition(event.position().toPoint())
        line = cursor.block().text()
        pos = len(line.encode("utf-16-le")[: 2 * cursor.positionInBlock()].decode("utf-16-le", "ignore"))
        return target_at(line, pos)

    def mouseMoveEvent(self, event):
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if self._stamp(event) is not None else Qt.CursorShape.IBeamCursor
        )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            ms = self._stamp(event)
            if ms is not None:
                self.jump.emit(ms)


class ListeningNotes(QFrame):
    message = Signal(str)

    def __init__(self, library, player):
        super().__init__()
        self.setObjectName("sheet")
        self.library = library
        self.player = player
        self.fingerprint = ""
        self.path = None
        self.dirty = {}
        self.timer = QTimer(self, interval=500, singleShot=True)
        self.timer.timeout.connect(self.save)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)
        header = QHBoxLayout()
        header.addWidget(text("随听笔记", "section"))
        header.addStretch()
        stamp = tool("插入时间", "clock", self.insert_time)
        stamp.setToolTip("插入当前播放时间，点时间回听")
        header.addWidget(stamp)
        export = tool("", "save", self.export)
        export.setAccessibleName("导出笔记")
        export.setToolTip("导出 Markdown 笔记")
        header.addWidget(export)
        layout.addLayout(header)
        self.body = Editor()
        self.body.setMouseTracking(True)
        self.body.setStyleSheet("QPlainTextEdit {background:transparent; border:0; padding:0; font-size:14px;}")
        self.body.setPlaceholderText("记下没听清的表达，点击时间回听…")
        self.body.setMinimumHeight(42)
        self.highlighter = Highlight(self.body)
        layout.addWidget(self.body, 1)
        self.state = text("", "minor")
        layout.addWidget(self.state)
        self.body.textChanged.connect(self._changed)
        self.load("", None)

    def load(self, fingerprint, path):
        self.save()
        self.fingerprint = ""
        self.path = path
        data = self.dirty.get(fingerprint)
        if data is None:
            data = self.library.preference("notes:" + fingerprint, "") if fingerprint else ""
        self.body.setPlainText(data)
        self.fingerprint = fingerprint
        self.setEnabled(bool(fingerprint))
        self.state.setText("本地自动保存" if fingerprint else "正在读取素材…")

    def _changed(self):
        if self.fingerprint:
            self.dirty[self.fingerprint] = self.body.toPlainText()
            self.state.setText("正在保存…")
            self.timer.start()

    def save(self):
        for key in list(self.dirty):
            try:
                self.library.set_preference("notes:" + key, self.dirty[key])
                del self.dirty[key]
            except sqlite3.Error:
                self.state.setText("保存失败，请先导出笔记")
                return
            if key == self.fingerprint:
                self.state.setText("已保存在本机")

    def insert_time(self):
        cursor = self.body.textCursor()
        cursor.clearSelection()
        if not cursor.atBlockStart():
            cursor.insertBlock()
        cursor.insertText(f"[{clock(self.player.position())}] ")
        self.body.setTextCursor(cursor)
        self.body.setFocus()

    def export(self):
        if not self.path:
            return
        name, _ = QFileDialog.getSaveFileName(
            self, "导出笔记", str(self.path.with_suffix(".md")), "Markdown (*.md)"
        )
        if not name or Path(name).resolve() == self.path:
            return
        try:
            Path(name).write_text(f"# {self.path.stem}\n\n{self.body.toPlainText()}\n", encoding="utf8")
            self.message.emit("笔记已导出")
        except OSError as exc:
            self.message.emit(str(exc))
