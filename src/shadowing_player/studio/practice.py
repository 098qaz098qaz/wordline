"""A sentence-at-a-time dictation desk. Only mastery, never typed answers, is persisted."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from html import escape

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QTextEdit,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from shadowing_player.studio.reading import reading_blocks, utf16_positions, word_spans
from shadowing_player.studio.theme import DARK, colors, icon
from shadowing_player.studio.transcript_view import clock


_HAN = r"\u3400-\u9fff"
_WORD = rf"[^\W_{_HAN}]+"
_TOKENS = re.compile(rf"[{_HAN}]|{_WORD}(?:['’]{_WORD})*")


def _key(match):
    word = unicodedata.normalize("NFKC", match.group()).casefold()
    return word.replace("’", "").replace("'", "")


@dataclass(frozen=True)
class Mark:
    expected: list[tuple[int, int]]
    supplied: list[tuple[int, int]]
    wrong: int
    missing: int
    extra: int

    @property
    def correct(self) -> bool:
        return not self.expected and not self.supplied


def compare(reference: str, answer: str) -> Mark:
    """Keep original character offsets for highlighting, including mixed Chinese/English."""
    left, right = (list(_TOKENS.finditer(text)) for text in (reference, answer))
    matcher = SequenceMatcher(None, list(map(_key, left)), list(map(_key, right)), autojunk=False)
    expected, supplied = [], []
    wrong = missing = extra = 0
    for kind, a, b, c, d in matcher.get_opcodes():
        if kind == "equal":
            continue
        pairs = min(b - a, d - c)
        wrong += pairs
        missing += b - a - pairs
        extra += d - c - pairs
        expected.extend(match.span() for match in left[a:b])
        supplied.extend(match.span() for match in right[c:d])
    return Mark(expected, supplied, wrong, missing, extra)


class _Progress(QWidget):
    """Clickable sentence strip with status ticks and a position marker."""

    jump = Signal(int)

    def __init__(self):
        super().__init__()
        self.index = 0
        self.status = []
        self.setFixedHeight(18)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("听写进度，单击可跳转到指定句子")

    def paintEvent(self, _event):
        if not self.status:
            return
        palette = colors(self)
        paint = QPainter(self)
        paint.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint.setPen(Qt.PenStyle.NoPen)
        step = self.width() / len(self.status)
        gap = min(3, step * 0.2) if step >= 4 else 0
        # On very long recordings render at most one mark per logical pixel.
        stride = max(1, int(1 / max(0.0001, step)))
        for i in range(0, len(self.status), stride):
            state = self.status[i]
            color = palette.rule if state is None else (palette.accent if state else "#D88C46")
            paint.setBrush(QColor(color))
            paint.drawRoundedRect(QRectF(i * step, 6, step * stride - gap, 5), 2, 2)
        paint.setBrush(QColor(palette.accent))
        paint.drawRoundedRect(QRectF(self.index * step, 2, max(3, step - gap), 13), 2, 2)
        paint.end()

    def _at(self, event):
        index = int(event.position().x() * len(self.status) / max(1, self.width()))
        return max(0, min(index, len(self.status) - 1))

    def mouseMoveEvent(self, event):
        if self.status:
            index = self._at(event)
            label = {True: "已掌握", False: "待重练", None: "未练习"}[self.status[index]]
            QToolTip.showText(event.globalPosition().toPoint(), f"第 {index + 1} 句 · {label}", self)

    def mousePressEvent(self, event):
        if self.status and event.button() == Qt.MouseButton.LeftButton:
            self.jump.emit(self._at(event))


class _Prompt(QTextBrowser):
    """Center short prompts in the desk while allowing long answers to scroll."""

    def showEvent(self, event):
        super().showEvent(event)
        self.center_content()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.center_content()

    def center_content(self):
        if not self.isVisible():
            return
        height = int(self.document().size().height()) + 2
        top = max(0, (self.contentsRect().height() - height) // 2)
        if self.viewportMargins().top() != top:
            self.setViewportMargins(0, top, 0, 0)


class PracticeView(QWidget):
    play_segment = Signal(int)
    audition_word = Signal(int, int)
    exit_requested = Signal()

    def __init__(self, library):
        super().__init__()
        self.library = library
        self.segments = []
        self.translations = []
        self.rows = []
        self.row = -1
        self.mark = None
        self.answers = {}
        self.drafts = {}
        self.key = ""
        self.saved = True

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.desk = QFrame()
        self.desk.setObjectName("practiceDesk")
        self.desk.setMaximumWidth(860)
        self.desk.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer.addWidget(self.desk)
        body = QVBoxLayout(self.desk)
        body.setSpacing(7)
        body.setContentsMargins(16, 10, 16, 12)

        def button(text, callback, tooltip="", *, check=False):
            item = QPushButton(text)
            item.setCheckable(check)
            item.clicked.connect(callback)
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            if tooltip:
                item.setToolTip(tooltip)
            return item

        head = QHBoxLayout()
        self.ordinal = QLabel()
        self.ordinal.setObjectName("practiceOrder")
        self.mastery = QLabel()
        self.mastery.setObjectName("practiceCaption")
        head.addWidget(self.ordinal)
        head.addWidget(self.mastery)
        head.addStretch()
        self.review = button("只练错句", self._review, "复习这份音频中尚未答对的句子", check=True)
        self.leave = button("退出练习", self.exit_requested.emit, "返回字幕  Esc")
        head.addWidget(self.review)
        head.addWidget(self.leave)
        body.addLayout(head)

        self.progress = _Progress()
        self.progress.jump.connect(self._jump)
        body.addWidget(self.progress)

        self.prompt = _Prompt()
        self.prompt.setObjectName("practicePrompt")
        self.prompt.setAccessibleName("听写提示与核对结果")
        self.prompt.setOpenLinks(False)
        self.prompt.anchorClicked.connect(self._hear_word)
        self.prompt.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.prompt.setMinimumHeight(62)
        self.prompt.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        body.addWidget(self.prompt, 3)

        guide = QHBoxLayout()
        self.listen = button("听本句", self.replay, "重听这一句  Ctrl+R")
        self.time = QLabel()
        self.time.setObjectName("practiceClock")
        self.hint = button("首字母", self._show_prompt, "按词显示首字母提示", check=True)
        self.gloss = button("看译文", self._show_prompt, "显示或隐藏本句译文", check=True)
        guide.addWidget(self.listen)
        guide.addWidget(self.time)
        guide.addStretch()
        guide.addWidget(self.hint)
        guide.addWidget(self.gloss)
        body.addLayout(guide)

        self.entry = QPlainTextEdit()
        self.entry.setObjectName("practiceAnswer")
        self.entry.setAccessibleName("听写内容")
        self.entry.setPlaceholderText("写下听到的内容，忽略大小写和标点…")
        self.entry.setTabChangesFocus(True)
        self.entry.setMinimumHeight(62)
        self.entry.setMaximumHeight(190)
        self.entry.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.entry.textChanged.connect(self._edited)
        body.addWidget(self.entry, 2)

        nav = QHBoxLayout()
        self.previous = button("上一句", lambda: self._jump(self.rows.index(self.row) - 1))
        self.next = button("下一句", lambda: self._jump(self.rows.index(self.row) + 1))
        self.tip = QLabel("Ctrl + Enter")
        self.tip.setObjectName("practiceCaption")
        self.retry = button("重写", self._retry, "清空本句，重新听写")
        self.check = button("核对答案", self._submit, "核对答案或继续  Ctrl+Enter")
        self.check.setObjectName("primary")
        nav.addWidget(self.previous)
        nav.addWidget(self.next)
        nav.addStretch()
        nav.addWidget(self.tip)
        nav.addWidget(self.retry)
        nav.addWidget(self.check)
        body.addLayout(nav)

        for key, callback in (
            ("Ctrl+Return", self._submit),
            ("Ctrl+Enter", self._submit),
            ("Ctrl+R", self.replay),
            ("Esc", self.exit_requested.emit),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.load([], "")
        self.refresh_theme()

    def refresh_theme(self):
        c = colors(self)
        self.desk.setStyleSheet(f"""
            QFrame#practiceDesk {{ background: {c.surface}; border-radius: 12px; }}
            QLabel#practiceOrder {{ color: {c.accent}; font-size: 16px; font-weight: 650; }}
            QLabel#practiceCaption {{ color: {c.muted}; font-size: 12px; }}
            QLabel#practiceClock {{ color: {c.muted}; font: 13px Consolas; }}
            QPlainTextEdit#practiceAnswer {{
                background: {c.base}; border: 1px solid {c.rule}; border-radius: 10px;
                padding: 8px 12px; font: 17px 'Segoe UI', 'Microsoft YaHei UI';
                selection-background-color: {c.word}; selection-color: {c.ink};
            }}
            QPlainTextEdit#practiceAnswer:focus {{ border-color: {c.accent}; }}
            QTextBrowser#practicePrompt {{ border: none; background: transparent; }}
            QPushButton {{ padding: 1px 9px; border-radius: 6px; }}
            QPushButton:checked {{ color: {c.accent}; background: {c.soft}; }}
        """)
        self.listen.setIcon(icon("sound", c.accent))
        self.progress.update()
        self._show_prompt()

    def load(self, segments, fingerprint: str, start_row: int = 0):
        self.segments = segments
        key = "dictation:" + fingerprint if fingerprint else ""
        if key != self.key or not segments:
            self.translations = []
            self.drafts = {}
        self.key = key
        self.answers = {}
        self.saved = True
        if key:
            try:
                raw = json.loads(self.library.preference(key, "{}"))
                if isinstance(raw, dict):
                    self.answers = {k: v for k, v in raw.items() if isinstance(v, bool)}
            except (ValueError, sqlite3.Error):
                self.saved = False
        self.blocks = {
            b.primary: b.spoken for b in reading_blocks(segments) if _TOKENS.search(segments[b.primary].text)
        }
        self.ids = {
            i: f"{segments[i].start_ms}."
            + hashlib.sha256(segments[i].text.strip().encode("utf-8")).hexdigest()[:16]
            for i in self.blocks
        }
        self.review.setChecked(False)
        self.rows = list(self.blocks)
        self.row = -1
        if self.rows:
            row = next((r for r, spoken in self.blocks.items() if start_row in spoken), start_row)
            self._jump(min(range(len(self.rows)), key=lambda i: abs(self.rows[i] - row)), play=False)
        else:
            self.mark = None
            self.entry.clear()
            self._sync()
            self._show_prompt()

    def set_translations(self, translations):
        self.translations = translations or []
        self._sync()
        self._show_prompt()

    def focus_input(self):
        (self.entry if self.row >= 0 and self.mark is None else self.check).setFocus()

    def replay(self):
        if self.row >= 0:
            self.play_segment.emit(self.row)
            self.focus_input()

    def _hear_word(self, link):
        if self.row >= 0 and link.scheme() == "word" and link.path().isdecimal():
            column = int(link.path())
            if column < len(self.segments[self.row].words):
                self.audition_word.emit(self.row, column)
                self.focus_input()

    def _mistakes(self):
        return [row for row in self.blocks if self.answers.get(self.ids[row]) is False]

    def _review(self, checked):
        self.rows = self._mistakes() if checked else list(self.blocks)
        if not self.rows:
            self.review.setChecked(False)
            self.rows = list(self.blocks)
        self._jump(self.rows.index(self.row) if self.row in self.rows else 0)

    def _jump(self, index, *, play=True):
        if not 0 <= index < len(self.rows):
            return
        self.row = self.rows[index]
        self.mark = None
        self.spans = word_spans(self.segments[self.row])
        self.hint.setChecked(False)
        self.gloss.setChecked(False)
        self.entry.setReadOnly(False)
        self.entry.setPlainText(self.drafts.get(self.ids[self.row], ""))
        self.entry.moveCursor(QTextCursor.MoveOperation.End)
        self._sync()
        self._show_prompt()
        if play:
            self.replay()

    def _translation(self):
        if self.row < 0:
            return ""
        native = " ".join(self.segments[r].text.strip() for r in self.blocks[self.row])
        return native or (self.translations[self.row] if self.row < len(self.translations) else "")

    def _edited(self):
        if self.row < 0 or self.mark is not None:
            return
        answer = self.entry.toPlainText()
        self.check.setText("核对答案" if _TOKENS.search(answer) else "查看答案")
        key = self.ids[self.row]
        if answer:
            self.drafts[key] = answer
        else:
            self.drafts.pop(key, None)

    def _submit(self):
        if self.row < 0:
            return
        if self.mark is not None:
            index = self.rows.index(self.row)
            if index == len(self.rows) - 1:
                if self._mistakes():
                    self.review.setChecked(True)
                    self._review(True)
                else:
                    self.exit_requested.emit()
            else:
                self._jump(index + 1)
            return
        self.mark = compare(self.segments[self.row].text, self.entry.toPlainText())
        self.entry.setReadOnly(True)
        key = self.ids[self.row]
        self.drafts.pop(key, None)
        self.answers[key] = self.mark.correct
        if self.key:
            try:
                self.library.set_preference(self.key, json.dumps(self.answers))
                self.saved = True
            except sqlite3.Error:
                self.saved = False
        self._sync()
        self._show_prompt()
        self.check.setFocus()

    def _retry(self):
        if self.row >= 0:
            self.drafts.pop(self.ids[self.row], None)
            self._jump(self.rows.index(self.row))

    def _sync(self):
        count = len(self.rows)
        index = self.rows.index(self.row) if self.row in self.rows else -1
        mastered = sum(self.answers.get(k) is True for k in self.ids.values())
        failures = len(self._mistakes())
        self.ordinal.setText(f"第 {index + 1} / {count} 句" if count else "逐句听写")
        self.mastery.setText(f"掌握 {mastered}/{len(self.blocks)}" if self.saved else "进度未保存")
        self.review.setText(f"只练错句 {failures}")
        self.review.setEnabled(bool(failures) or self.review.isChecked())
        self.progress.index = index
        self.progress.status = [self.answers.get(self.ids[row]) for row in self.rows]
        self.progress.update()
        self.time.setText(clock(self.segments[self.row].start_ms) if count else "")
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < count)
        self.listen.setEnabled(bool(count))
        self.hint.setEnabled(bool(count) and self.mark is None)
        self.gloss.setEnabled(bool(self._translation()))
        self.entry.setEnabled(bool(count))
        self.check.setEnabled(bool(count))
        self.retry.setVisible(self.mark is not None)
        if self.mark is not None:
            self.check.setText("继续" if index + 1 < count else ("复习错句" if failures else "完成练习"))
        else:
            self._edited()

    def _show_prompt(self):
        c = colors(self)
        self.entry.setExtraSelections([])
        if self.row < 0:
            self.prompt.setPlainText("字幕就绪后，可以在这里逐句听写。")
            self.prompt.center_content()
            return
        if self.isVisible() and self.mark is None and self.sender() in (self.hint, self.gloss):
            self.entry.setFocus()
        reference = self.segments[self.row].text
        warning = "#F6B67A" if c is DARK else "#A65122"
        if self.mark is not None:
            mark = self.mark
            stats = [(mark.wrong, "错写"), (mark.missing, "漏写"), (mark.extra, "多写")]
            title = "完全正确" if mark.correct else "   ·   ".join(f"{name} {n}" for n, name in stats if n)
            if not _TOKENS.search(self.entry.toPlainText()):
                title = "已查看答案，加入错句复习"
            phrase = self._words(reference, c.ink, warning)
            self._highlight_supplied(mark, warning)
        else:
            words = _TOKENS.findall(reference)
            title = f"听写  ·  {len(words)} 词" if not re.search(rf"[{_HAN}]", reference) else "听写"
            if self.spans or self.hint.isChecked():
                if self.spans:
                    title += "   ·   点横线复听单词"
                phrase = self._words(reference, c.accent, warning)
            else:
                phrase = "先听一句，再凭记忆写下来"
        gloss = self._translation() if self.gloss.isChecked() else ""
        self.prompt.setHtml(
            f'<div align="center" style="color:{c.accent};font-size:13px;font-weight:600;">{title}</div>'
            f'<p align="center" style="margin-top:7px;font-size:20px;color:{c.ink};">{phrase}</p>'
            + (
                f'<p align="center" style="margin-top:6px;color:{c.muted};">{escape(gloss)}</p>'
                if gloss
                else ""
            )
        )
        self.prompt.center_content()

    def _words(self, reference, ink, warning):
        errors = set(self.mark.expected) if self.mark else set()
        last = span_index = 0
        parts = []
        for token in _TOKENS.finditer(reference):
            a, b = token.span()
            parts.append(escape(reference[last:a]))
            last = b
            while span_index < len(self.spans) and self.spans[span_index][2] <= a:
                span_index += 1
            timed = span_index < len(self.spans) and self.spans[span_index][1] < b
            opener = f'a href="word:{self.spans[span_index][0]}"' if timed else "span"
            closer = "a" if timed else "span"
            style = (
                f"color:{warning};font-weight:650;text-decoration:underline"
                if token.span() in errors
                else f"color:{ink};text-decoration:none"
            )
            if self.mark:
                text = escape(token.group())
            else:
                initial = token[0][0] if self.hint.isChecked() and b - a > 1 else ""
                text = escape(initial) + "﹍"
            parts.append(f'<{opener} style="{style}">{text}</{closer}>')
        parts.append(escape(reference[last:]))
        return "".join(parts)

    def _highlight_supplied(self, mark, warning):
        positions = utf16_positions(self.entry.toPlainText())
        selections = []
        for a, b in mark.supplied:
            selected = QTextEdit.ExtraSelection()
            cursor = self.entry.textCursor()
            cursor.setPosition(positions[a])
            cursor.setPosition(positions[b], QTextCursor.MoveMode.KeepAnchor)
            selected.cursor = cursor
            selected.format.setForeground(QColor(warning))
            selected.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SingleUnderline)
            selections.append(selected)
        self.entry.setExtraSelections(selections)
