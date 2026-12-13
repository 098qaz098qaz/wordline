from __future__ import annotations

from bisect import bisect_right
from itertools import groupby
import re

from PySide6.QtCore import QPoint, QRect, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QSyntaxHighlighter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import QTextBrowser, QTextEdit

from shadowing_player.studio.library import vocabulary_word
from shadowing_player.studio.reading import reading_blocks, word_spans
from shadowing_player.studio.text import HAN, word_separator
from shadowing_player.studio.shortcut_settings import MODIFIER_MASK
from shadowing_player.studio.theme import colors
from shadowing_player.studio.transcript_view import clock, query_ranges, query_style
from shadowing_player.transcription.postprocessor import TranscriptSegment


class _SearchHighlights(QSyntaxHighlighter):
    """Find ranges on text changes only, independently of the playhead."""

    def __init__(self, document):
        self.query = ""
        self.style = QTextCharFormat()
        super().__init__(document)

    def highlightBlock(self, text: str) -> None:
        for offset, length in query_ranges(text, self.query):
            self.setFormat(offset, length, self.style)


class FullTranscriptView(QTextBrowser):
    show_margin_times = True
    play_word = Signal(int, int)
    audition_word = Signal(int, int)
    save_word = Signal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.setAccessibleName("全文字幕，左键播放单词，右键加入生词本")
        self.anchorClicked.connect(self._activate)
        self.segments: list[TranscriptSegment] = []
        self.source_text = False
        self.translations: list[str] = []
        self.show_translation = True
        self.word_click_gesture = (Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
        self.single_word_click = False
        self.saved_words: set[str] = set()
        self.word_ranges: dict[tuple[int, int], tuple[int, int]] = {}
        self.row_starts: dict[int, int] = {}
        self._paragraph_starts: list[int] = []
        self._paragraph_rows: list[int] = []
        self._margin_width = 0
        self.reading_size = 16
        self.highlights = _SearchHighlights(self.document())
        self.hovered = None
        self.active = (-1, -1)
        self._render()

    def replace(self, segments: list[TranscriptSegment], *, source_text: bool = False) -> None:
        self.segments = segments
        self.source_text = source_text
        self.translations = []
        self.active = (-1, -1)
        self._render()
        self.verticalScrollBar().setValue(0)

    def set_translations(self, translations: list[str]) -> None:
        self.translations = translations
        if self.show_translation:
            self._render()

    def set_translation_visible(self, visible: bool) -> None:
        self.show_translation = visible
        if self.translations:
            self._render()

    def set_saved_words(self, words: set[str]) -> None:
        if words != self.saved_words:
            self.saved_words = words
            self._render()

    def set_reading_size(self, points: int) -> None:
        size = min(23, max(12, int(points)))
        if size != self.reading_size:
            self.reading_size = size
            self._render()
            self.scroll_to_active()

    def set_query(self, query: str) -> None:
        if self.highlights.query != query:
            self.highlights.query = query
            self.highlights.style = query_style(self)
            self.highlights.rehighlight()

    def reveal_row(self, row: int) -> None:
        if row not in self.row_starts:
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(self.row_starts[row])
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + self.cursorRect(cursor).top() - self.viewport().height() // 4)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._set_margins()
        if not self.show_margin_times:
            self.scroll_to_active()

    def _set_margins(self) -> None:
        width = self.viewport().width()
        frame = self.document().rootFrame()
        fmt = frame.frameFormat()
        pad = 14 if width < 540 else 26
        if self.show_margin_times:
            # Protect the text measure on wide desktops, and drop the gutter
            # altogether when a drawer leaves only a narrow reading column.
            self._margin_width = 56 if width >= 510 else 0
            pad = max(pad, (width - self.reading_size * 45 - self._margin_width) // 2)
        else:
            pad = max(pad, (width - self.reading_size * 53) // 2)
        if (fmt.leftMargin(), fmt.rightMargin()) != (pad + self._margin_width, pad):
            fmt.setLeftMargin(pad + self._margin_width)
            fmt.setRightMargin(pad)
            frame.setFrameFormat(fmt)

    def _reset_document(self) -> None:
        self.clear()
        self.word_ranges.clear()
        self.row_starts.clear()
        self._paragraph_rows.clear()
        self._paragraph_starts.clear()
        self.hovered = None
        self.highlights.style = query_style(self)
        self.document().setUndoRedoEnabled(False)
        self.document().setDocumentMargin(12)
        self._set_margins()

    def _render(self) -> None:
        scroll = self.verticalScrollBar().value()
        self._reset_document()
        document = self.document()
        cursor = QTextCursor(document)
        original = QTextCharFormat()
        original.setFontFamilies(["Georgia", "Microsoft YaHei UI"])
        original.setFontPointSize(self.reading_size)
        original.setForeground(QColor(colors(self).ink))
        translation = QTextCharFormat()
        translation.setFontFamilies(["Microsoft YaHei UI"])
        translation.setFontPointSize(max(10.5, self.reading_size * 0.7))
        translation.setForeground(QColor(colors(self).muted))
        paragraph = QTextBlockFormat()
        paragraph.setLineHeight(148, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.beginEditBlock()
        note = QTextBlockFormat(paragraph)
        note.setLineHeight(146, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        note.setTopMargin(3)
        cursor.setBlockFormat(paragraph)
        for index, (rows, spoken) in enumerate(self._paragraphs()):
            if index and not self.source_text:
                heading = QTextBlockFormat(paragraph)
                heading.setTopMargin(17)
                cursor.insertBlock(heading, original)
            for position, row in enumerate(rows):
                if position and not self.source_text:
                    previous = self.segments[rows[position - 1]].text
                    cursor.insertText(word_separator(previous, self.segments[row].text), original)
                self._insert_cue(cursor, row, original)
            self._paragraph_starts.append(self.row_starts[rows[0]])
            self._paragraph_rows.append(rows[0])
            if spoken:
                cursor.insertBlock(note, translation)
                for position, row in enumerate(spoken):
                    if position:
                        previous = self.segments[spoken[position - 1]].text
                        cursor.insertText(
                            word_separator(previous, self.segments[row].text) or "　", translation
                        )
                    self._insert_cue(cursor, row, translation)
            text = "" if spoken else "  ".join(value for row in rows if (value := self._translation_at(row)))
            if text:
                cursor.insertBlock(note, translation)
                cursor.insertText(text, translation)
        if not self.segments:
            cursor.insertText("导入音频或视频后，全文字幕会显示在这里。", translation)
        cursor.endEditBlock()
        self.verticalScrollBar().setValue(scroll)
        self._paint_active()

    def _translation_at(self, row: int) -> str:
        return self.translations[row] if self.show_translation and row < len(self.translations) else ""

    def _paragraphs(self):
        if self.source_text:
            group = 0
            keys = []
            for cue in self.segments:
                if re.match(r"^\s*\n[ \t]*\n", cue.text):
                    group += 1
                keys.append(group)
            for _, rows in groupby(range(len(keys)), key=keys.__getitem__):
                yield tuple(rows), ()
            return
        blocks = reading_blocks(self.segments)
        pending = []
        size = 0
        for block in blocks:
            row = block.primary
            cue = self.segments[row]
            paired = bool(block.spoken or self._translation_at(row))
            if pending and (
                paired
                or size >= 260
                or cue.start_ms - self.segments[pending[-1]].end_ms > 1800
                or bool(HAN.search(cue.text)) != bool(HAN.search(self.segments[pending[-1]].text))
            ):
                yield tuple(pending), ()
                pending, size = [], 0
            if paired:
                yield (row,), block.spoken
            else:
                pending.append(row)
                size += len(cue.text)
        if pending:
            yield tuple(pending), ()

    def _insert_cue(
        self, cursor: QTextCursor, row: int, format_: QTextCharFormat, *, strip: bool = False, excerpt: int = 0
    ) -> None:
        cue = self.segments[row]
        first = len(cue.text) - len(cue.text.lstrip())
        last = len(cue.text.rstrip()) if strip else len(cue.text)
        spans = word_spans(cue)
        if not strip:
            cursor.insertText(cue.text[:first], format_)
        # Negative excerpts display the end of the preceding sentence.
        # Clip at word boundaries so context still has correct click targets.
        if excerpt < 0 and last - first > -excerpt:
            first = next((start for _, start, _ in spans if start >= last + excerpt), last + excerpt)
            cursor.insertText("… ", format_)
        elif excerpt > 0 and last - first > excerpt:
            last = next((end for _, _, end in reversed(spans) if end <= first + excerpt), first + excerpt)
        previous = first
        self.row_starts[row] = cursor.position()
        for column, left, right in spans:
            if left < previous or right > last:
                continue
            cursor.insertText(cue.text[previous:left], format_)
            word_format = QTextCharFormat(format_)
            word_format.setAnchor(True)
            word_format.setAnchorHref(f"word:{row}:{column}")
            if vocabulary_word(cue.words[column].text) in self.saved_words:
                word_format.setFontUnderline(True)
                word_format.setUnderlineColor(QColor(colors(self).accent))
            start = cursor.position()
            cursor.insertText(cue.text[left:right], word_format)
            self.word_ranges[row, column] = (start, cursor.position())
            previous = right
        cursor.insertText(cue.text[previous:last], format_)
        if excerpt > 0 and last < len(cue.text.rstrip()):
            cursor.insertText(" …", format_)

    def highlight(self, row: int, column: int, *, follow: bool) -> None:
        if self.active != (row, column):
            self.active = (row, column)
            self._paint_active()
            if follow:
                self.scroll_to_active()

    def _cursor_for(self, address) -> QTextCursor | None:
        position = self.word_ranges.get(address)
        if position is None:
            return None
        cursor = QTextCursor(self.document())
        cursor.setPosition(position[0])
        cursor.setPosition(position[1], QTextCursor.MoveMode.KeepAnchor)
        return cursor

    def _cursor_for_active(self) -> QTextCursor | None:
        return self._cursor_for(self.active)

    def _paint_active(self) -> None:
        c = colors(self)
        selections = []
        for address, fill, ink in ((self.hovered, c.soft, c.accent), (self.active, c.word, c.ink)):
            cursor = self._cursor_for(address)
            if cursor is None:
                continue
            selected = QTextEdit.ExtraSelection()
            selected.cursor = cursor
            selected.format.setBackground(QColor(fill))
            selected.format.setForeground(QColor(ink))
            selections.append(selected)
        self.setExtraSelections(selections)
        if self._margin_width:
            self.viewport().update()

    def _visible_timestamps(self):
        if not self._margin_width or not self._paragraph_starts:
            return
        cursor = self.cursorForPosition(QPoint(0, 0))
        first = max(0, bisect_right(self._paragraph_starts, cursor.position()) - 1)
        x = int(self.document().rootFrame().frameFormat().leftMargin()) - self._margin_width
        for i in range(first, len(self._paragraph_rows)):
            cursor.setPosition(self._paragraph_starts[i])
            rect = self.cursorRect(cursor)
            if rect.top() > self.viewport().height():
                break
            yield self._paragraph_rows[i], QRect(x, rect.top(), self._margin_width - 4, rect.height())

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._margin_width or not self._paragraph_rows:
            return
        c = colors(self)
        painter = QPainter(self.viewport())
        font = QFont("Consolas")
        font.setPixelSize(12)
        painter.setFont(font)
        paragraph = bisect_right(self._paragraph_rows, self.active[0]) - 1
        current = self._paragraph_rows[paragraph] if paragraph >= 0 else -1
        for row, rect in self._visible_timestamps():
            painter.setPen(QColor(c.accent if row == current else c.muted))
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, clock(self.segments[row].start_ms))
            if row == current:
                painter.fillRect(rect.right() - 6, rect.top() + 3, 2, rect.height() - 6, QColor(c.accent))
        painter.end()

    def _timestamp_word(self, point):
        for row, rect in self._visible_timestamps():
            if rect.contains(point) and self.segments[row].words:
                return row, 0
        return None

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        point = event.position().toPoint()
        hovered = self._word_address(self.anchorAt(point))
        if hovered is None and self._timestamp_word(point) is not None:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        if hovered != self.hovered:
            self.hovered = hovered
            self._paint_active()

    def leaveEvent(self, event) -> None:
        self.hovered = None
        self._paint_active()
        super().leaveEvent(event)

    def scroll_to_active(self) -> None:
        cursor = self._cursor_for_active()
        if cursor is not None and not self.textCursor().hasSelection():
            word = self.cursorRect(cursor)
            visible = self.viewport().rect().adjusted(0, 8, 0, -8)
            if not visible.contains(word):
                bar = self.verticalScrollBar()
                bar.setValue(bar.value() + word.center().y() - visible.height() // 2)

    @staticmethod
    def _word_address(anchor: str) -> tuple[int, int] | None:
        scheme, _, path = anchor.partition(":")
        if scheme != "word":
            return None
        row, _, column = path.partition(":")
        if row.isdigit() and column.isdigit():
            return int(row), int(column)
        return None

    def _activate(self, url: QUrl) -> None:
        address = self._word_address(url.toString())
        if address is not None:
            self.play_word.emit(*address)

    def contextMenuEvent(self, event) -> None:
        if self._word_address(self.anchorAt(event.pos())) is None:
            super().contextMenuEvent(event)
        else:
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            address = self._timestamp_word(event.position().toPoint())
            if address is not None:
                self.play_word.emit(*address)
                event.accept()
                return
        address = self._word_address(self.anchorAt(event.position().toPoint()))
        if address is not None:
            gesture = event.button(), event.modifiers() & MODIFIER_MASK
            if gesture == self.word_click_gesture:
                signal = self.play_word if self.single_word_click else self.audition_word
                signal.emit(*address)
            elif event.button() == Qt.MouseButton.LeftButton and self.single_word_click:
                self.audition_word.emit(*address)
            elif event.button() == Qt.MouseButton.RightButton:
                self.save_word.emit(*address)
            else:
                super().mouseReleaseEvent(event)
                return
            event.accept()
            return
        super().mouseReleaseEvent(event)
