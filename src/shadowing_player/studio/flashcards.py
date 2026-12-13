"""Cloze cards based on the user's saved vocabulary and original media."""

from __future__ import annotations

from html import escape
from pathlib import Path
import re
import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
)

from shadowing_player.studio.library import StudyLibrary, VocabularyEntry
from shadowing_player.studio.theme import Picker, colors, icon
from shadowing_player.studio.transcript_view import clock


def review_states(library: StudyLibrary) -> dict[str, bool]:
    """Unknown words have no grade. Removing a saved word removes its grade."""
    with library.connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS vocabulary_reviews (
            word TEXT PRIMARY KEY REFERENCES vocabulary(word) ON DELETE CASCADE,
            mastered INTEGER NOT NULL
        )""")
        rows = db.execute("SELECT word, mastered FROM vocabulary_reviews")
        return {word: bool(mastered) for word, mastered in rows}


def _cloze(text: str, word: str, reveal: bool, accent: str) -> str:
    # Require full Latin tokens but allow adjacent Han characters.
    token = re.escape(word).replace("'", "['’]")
    pattern = re.compile(r"(?<![a-z0-9])" + token + r"(?![a-z0-9])", re.I)
    pieces = []
    previous = 0
    for match in pattern.finditer(text):
        pieces.append(escape(text[previous : match.start()]))
        mark = escape(match.group()) if reveal else "______"
        pieces.append(f'<span style="color:{accent};font-weight:bold">{mark}</span>')
        previous = match.end()
    if not pieces:
        return escape(text) if reveal else "______"
    pieces.append(escape(text[previous:]))
    return "".join(pieces)


class CardText(QTextBrowser):
    """Center short prompts, keeping a scrollbar for long quotes."""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.center_text()

    def center_text(self) -> None:
        doc = self.document()
        frame = doc.rootFrame()
        fmt = frame.frameFormat()
        content = doc.size().height() - fmt.topMargin()
        margin = max(4, (self.viewport().height() - content) // 2)
        if fmt.topMargin() != margin:
            fmt.setTopMargin(margin)
            frame.setFrameFormat(fmt)


class ReviewDialog(QDialog):
    play_source = Signal(object)

    def __init__(self, parent, library: StudyLibrary, entries: list[VocabularyEntry]):
        super().__init__(parent)
        self.library = library
        self.entries = list(entries)
        self.grades = review_states(library)
        self.setWindowTitle("生词复习")
        self.resize(630, 430)
        c = colors(self)
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 20, 24, 20)
        body.setSpacing(14)
        header = QHBoxLayout()
        header.addWidget(QLabel("生词复习", objectName="section"))
        self.progress_label = QLabel(objectName="clock")
        header.addWidget(self.progress_label)
        header.addStretch()
        self.scope = Picker()
        self.scope.addItems(["待复习", "全部生词", "已掌握"])
        self.scope.setAccessibleName("复习范围")
        header.addWidget(self.scope)
        body.addLayout(header)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        body.addWidget(self.progress)

        card = QFrame(objectName="sheet")
        panel = QVBoxLayout(card)
        panel.setContentsMargins(20, 14, 20, 14)
        top = QHBoxLayout()
        self.mode = QLabel(objectName="badge")
        top.addWidget(self.mode)
        top.addStretch()
        self.play = QPushButton("听原声", objectName="flat")
        self.play.setIcon(icon("sound", c.accent))
        self.play.clicked.connect(self._play)
        top.addWidget(self.play)
        panel.addLayout(top)
        self.sentence = CardText()
        self.sentence.setAccessibleName("生词语境")
        self.sentence.setOpenLinks(False)
        self.sentence.setMinimumHeight(105)
        panel.addWidget(self.sentence, 1)
        self.detail = QLabel(objectName="muted")
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        panel.addWidget(self.detail)
        body.addWidget(card, 1)
        action_row = QHBoxLayout()
        self.close_button = QPushButton("结束复习", objectName="quiet")
        self.close_button.clicked.connect(self.accept)
        action_row.addWidget(self.close_button)
        action_row.addStretch()
        self.hint = QPushButton("提示")
        self.hint.clicked.connect(self._hint)
        self.show_answer = QPushButton("查看答案", objectName="primary")
        self.show_answer.clicked.connect(self._reveal)
        self.again = QPushButton("再练一次")
        self.again.clicked.connect(lambda: self._grade(False))
        self.known = QPushButton("已掌握", objectName="primary")
        self.known.clicked.connect(lambda: self._grade(True))
        self.repeat = QPushButton("复习剩余生词", objectName="primary")
        self.repeat.clicked.connect(self._restart)
        for button in (self.hint, self.show_answer, self.again, self.known, self.repeat):
            action_row.addWidget(button)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        body.addLayout(action_row)
        for key, button in (("Space", self.show_answer), ("1", self.again), ("2", self.known)):
            button.setToolTip(f"{button.text()}（{key}）")
            binding = QShortcut(QKeySequence(key), self)
            binding.setAutoRepeat(False)
            binding.activated.connect(lambda button=button: button.click() if button.isVisible() else None)
        self.scope.currentIndexChanged.connect(self._begin)
        self._begin()

    def _begin(self) -> None:
        scope = self.scope.currentIndex()
        self.deck = [
            entry for entry in self.entries if scope == 1 or self.grades.get(entry.word, False) == (scope == 2)
        ]
        self.deck.sort(key=lambda item: self.grades.get(item.word) is not False)
        self.index = 0
        self._present()

    def _restart(self) -> None:
        if self.scope.currentIndex() == 0:
            self._begin()
        else:
            self.scope.setCurrentIndex(0)

    def _present(self) -> None:
        size = len(self.deck)
        done = self.index >= size
        self.progress.setRange(0, max(1, size))
        self.progress.setValue(self.index)
        self.progress_label.setText(f"{min(self.index + 1, size)} / {size}")
        self.hint.setVisible(not done)
        self.show_answer.setVisible(not done)
        self.again.hide()
        self.known.hide()
        self.repeat.hide()
        self.play.setVisible(not done)
        if done:
            self.current = None
            self.mode.setText("本轮结束" if size else "复习进度")
            known = sum(bool(self.grades.get(entry.word)) for entry in self.entries)
            pending = len(self.entries) - known
            self._text(f"已掌握 {known} 个生词")
            self.detail.setText(
                f"还有 {pending} 个待复习"
                if pending
                else "已完成全部复习"
                if known
                else "右键点击字幕中的单词，即可加入生词本。"
            )
            self.repeat.setVisible(pending > 0)
            return

        self.current = self.deck[self.index]
        entry = self.current
        self.mode.setText("回忆缺失的词")
        available = not entry.demo and Path(entry.media_path).is_file()
        self.play.setEnabled(available)
        self.play.setToolTip("播放生词出处" if available else "未找到原媒体，仍可进行文字复习")
        self._text(_cloze(entry.context.strip(), entry.word, False, colors(self).accent))
        self.detail.setText("按空格键查看答案")

    def _text(self, text: str) -> None:
        c = colors(self)
        self.sentence.setHtml(
            f'<div style="font-family:Georgia, Microsoft YaHei UI; font-size:17pt; '
            f'line-height:145%; color:{c.ink}; text-align:center">{text}</div>'
        )
        self.sentence.center_text()
        self.sentence.verticalScrollBar().setValue(0)

    def _play(self) -> None:
        if self.current:
            self.play_source.emit(self.current)

    def _hint(self) -> None:
        word = self.current.word
        prefix = f"首字母 {word[0]}   ·   " if len(word) > 1 else ""
        self.detail.setText(f"{prefix}{len(word)} 个字符")

    def _reveal(self) -> None:
        entry = self.current
        c = colors(self)
        context = _cloze(entry.context.strip(), entry.word, True, c.accent)
        self._text(f'<span style="color:{c.accent};font-weight:bold">{escape(entry.word)}</span><br>{context}')
        self.detail.setText(f"{entry.media_title}   ·   {clock(entry.position_ms)}")
        self.mode.setText("核对答案")
        self.hint.hide()
        self.show_answer.hide()
        self.again.show()
        self.known.show()

    def _grade(self, known: bool) -> None:
        word = self.current.word
        try:
            with self.library.connection() as db:
                db.execute(
                    "INSERT OR REPLACE INTO vocabulary_reviews (word, mastered) VALUES (?, ?)",
                    (word, int(known)),
                )
        except sqlite3.Error:
            self.detail.setText("未能保存复习进度，请重试。")
            return
        self.grades[word] = known
        self.index += 1
        self._present()
