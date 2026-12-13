from __future__ import annotations

from functools import lru_cache
import re

from PySide6.QtCore import QEvent, QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QTextCharFormat, QTextLayout, QTextOption
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyledItemDelegate

from shadowing_player.studio.library import vocabulary_word
from shadowing_player.studio.reading import ReadingBlock, reading_blocks, utf16_positions, word_spans
from shadowing_player.studio.shortcut_settings import MODIFIER_MASK
from shadowing_player.studio.theme import colors, icon


def clock(ms: int) -> str:
    minutes, seconds = divmod(max(0, ms) // 1_000, 60)
    return f"{minutes:02d}:{seconds:02d}"


def query_ranges(text: str, query: str):
    """Qt's text offsets use UTF-16, including positions after emoji."""
    if query:
        offsets = utf16_positions(text)
        for match in re.finditer(re.escape(query), text, flags=re.IGNORECASE):
            start = offsets[match.start()]
            yield start, offsets[match.end()] - start


def query_style(view) -> QTextCharFormat:
    style = QTextCharFormat()
    dark = QColor(colors(view).surface).lightness() < 128
    style.setBackground(QColor("#675124" if dark else "#ffedb6"))
    style.setForeground(QColor(colors(view).ink))
    return style


class TranscriptModel(QAbstractListModel):
    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.segments = []
        self.blocks: list[ReadingBlock] = []

    def replace(self, segments, blocks: list[ReadingBlock]) -> None:
        self.beginResetModel()
        self.segments, self.blocks = segments, blocks
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.blocks)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            block = self.blocks[index.row()]
            return "\n".join(self.segments[row].text.strip() for row in (block.primary, *block.spoken))
        return None


class CardDelegate(QStyledItemDelegate):
    def __init__(self, view) -> None:
        super().__init__(view)
        self.view = view
        self.word_font = QFont(["Georgia", "Microsoft YaHei UI"])
        self.meta_font = QFont("Consolas")
        self.meta_font.setPixelSize(12)
        self.translation_font = QFont("Microsoft YaHei UI")
        self.set_reading_size(view.reading_size)
        self.refresh_icons()

    def set_reading_size(self, points: int) -> None:
        self.word_font.setPointSize(points)
        self.translation_font.setPointSizeF(max(10.5, points * 0.7))
        self.lane.cache_clear()
        self._layout.cache_clear()

    def _insets(self, width: int) -> tuple[int, int, int]:
        # Stack the controls above the sentence when video or the side panel
        # leaves little room. Painting and hit testing must use the same inset.
        if width < self.view.reading_size * 16 + 166:
            return 16, 36, 16
        gutter = max(0, (width - self.view.reading_size * 46 - 156) // 2)
        return 78 + gutter, 14, 78 + gutter

    def refresh_icons(self) -> None:
        c = colors(self.view)
        self.play_icon = icon("play", c.muted, 16)
        self.active_icon = icon("play", c.accent, 16)
        self.bookmark_icon = icon("bookmark", c.muted, 16)
        self.saved_icon = icon("bookmarked", c.accent, 16)

    @lru_cache(maxsize=512)
    def lane(self, row: int, width: int, secondary: bool):
        cue = self.view.transcript.segments[row]
        offsets = utf16_positions(cue.text)
        indent = offsets[len(cue.text) - len(cue.text.lstrip())]
        spans = [
            (column, offsets[start] - indent, offsets[end] - indent) for column, start, end in word_spans(cue)
        ]
        layout, height = self._layout(cue.text, width, secondary)
        return layout, height, spans

    @lru_cache(maxsize=512)
    def _layout(self, text: str, width: int, secondary: bool):
        # Subtitle rows display a continuous sentence. The full text retains the source lines.
        text = text.strip().replace("\n", " ").replace("\t", " ")
        layout = QTextLayout(text, self.translation_font if secondary else self.word_font)
        layout.setCacheEnabled(True)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        height = 0
        left, _, right = self._insets(width)
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(20, width - left - right))
            line.setPosition(QPointF(0, height))
            height += line.height() + max(4, round(line.height() * 0.24))
        layout.endLayout()
        return layout, height

    def _lanes(self, item: int, width: int):
        block = self.view.transcript.blocks[item]
        _, top, _ = self._insets(width)
        layout, height, spans = self.lane(block.primary, width, False)
        yield block.primary, top, layout, height, spans, False
        y = top + height + 2
        if block.spoken:
            for row in block.spoken:
                layout, height, spans = self.lane(row, width, True)
                yield row, y, layout, height, spans, True
                y += height
        elif translation := self.view.translation_at(block.primary):
            layout, height = self._layout(translation, width, True)
            yield -1, y, layout, height, (), True

    def sizeHint(self, option, index):
        width = self.view.viewport().width()
        height = max(y + height for _, y, _, height, _, _ in self._lanes(index.row(), width))
        return QSize(width, round(height) + 12)

    @staticmethod
    def bookmark_at(width: int, point: QPointF) -> bool:
        return QRectF(width - 38, 5, 36, 32).contains(point)

    @staticmethod
    def _word_rects(layout, start: int, end: int):
        for index in range(layout.lineCount()):
            line = layout.lineAt(index)
            left = max(start, line.textStart())
            right = min(end, line.textStart() + line.textLength())
            if left < right:
                x1, _ = line.cursorToX(left)
                x2, _ = line.cursorToX(right)
                yield QRectF(min(x1, x2), line.y(), abs(x2 - x1), line.height() + 2)

    def word_rect(self, item: int, width: int, row: int, column: int) -> QRectF:
        left, _, _ = self._insets(width)
        for cue, y, layout, _, spans, _ in self._lanes(item, width):
            if cue == row:
                for key, start, end in spans:
                    if key == column:
                        for rect in self._word_rects(layout, start, end):
                            return rect.translated(left, y)
        return QRectF()

    def word_at(self, item: int, width: int, point: QPointF) -> tuple[int, int]:
        left, _, _ = self._insets(width)
        for row, y, layout, height, spans, _ in self._lanes(item, width):
            if y <= point.y() < y + height:
                relative = point - QPointF(left, y)
                for column, start, end in spans:
                    if any(rect.contains(relative) for rect in self._word_rects(layout, start, end)):
                        return row, column
        return -1, -1

    def paint(self, painter: QPainter, option, index) -> None:
        item = index.row()
        block = self.view.transcript.blocks[item]
        cue = self.view.transcript.segments[block.primary]
        width, height = option.rect.width(), option.rect.height()
        active = self.view.item_for_row.get(self.view.current_row) == item
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(option.rect.topLeft())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, top, _ = self._insets(width)
        c = colors(self.view)
        hovered_item = item == self.view.hovered_item
        painter.setPen(Qt.PenStyle.NoPen)
        if active or hovered_item:
            painter.setBrush(QColor(c.soft if active else c.base))
            painter.drawRoundedRect(QRectF(2, 2, width - 4, height - 4), 11, 11)
            if active:
                painter.setBrush(QColor(c.accent))
                painter.drawRoundedRect(QRectF(2, 14, 3, height - 28), 1.5, 1.5)
        else:
            painter.fillRect(16, height - 1, width - 32, 1, QColor(c.rule))
        painter.setPen(QColor(c.accent if active else c.muted))
        painter.setFont(self.meta_font)
        baseline = 11 if top == 36 else top + max(0, self.view.reading_size - 12)
        painter.drawText(QRectF(16, baseline, 58, 20), Qt.AlignmentFlag.AlignVCenter, clock(cue.start_ms))
        play = self.active_icon if active or hovered_item else self.play_icon
        play.paint(painter, width - 62, baseline + 2, 16, 16)
        bookmark = self.saved_icon if cue.start_ms in self.view.bookmark_positions else self.bookmark_icon
        bookmark.paint(painter, width - 30, baseline + 2, 16, 16)
        for row, y, layout, _, spans, secondary in self._lanes(item, width):
            formats = []
            for offset, length in query_ranges(layout.text(), self.view.query):
                extent = QTextLayout.FormatRange()
                extent.start, extent.length, extent.format = offset, length, query_style(self.view)
                formats.append(extent)
            for column, start, end in spans:
                highlighted = (row, column) == (self.view.current_row, self.view.current_word)
                hovered = (row, column) == self.view.hovered_word
                text = self.view.transcript.segments[row].words[column].text
                saved = vocabulary_word(text) in self.view.saved_words
                if highlighted or hovered or saved:
                    style = QTextCharFormat()
                    if highlighted or hovered:
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QColor(c.word if highlighted else c.surface))
                        for box in self._word_rects(layout, start, end):
                            painter.drawRoundedRect(box.translated(left, y).adjusted(-2, -1, 2, 0), 4, 4)
                        if highlighted and self.view.query:
                            style.setBackground(QColor(c.word))
                        style.setForeground(QColor(c.ink if highlighted else c.accent))
                    if saved:
                        style.setFontUnderline(True)
                        style.setUnderlineColor(QColor(c.accent))
                    extent = QTextLayout.FormatRange()
                    extent.start, extent.length, extent.format = start, end - start, style
                    formats.append(extent)
            painter.setPen(QColor(c.muted if secondary else c.ink))
            layout.draw(painter, QPointF(left, y), formats)
        painter.restore()


class TranscriptView(QListView):
    play_segment = Signal(int)
    play_word = Signal(int, int)
    audition_word = Signal(int, int)
    pause_requested = Signal(int, int)
    save_word = Signal(int, int)
    bookmark_segment = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setAccessibleName("逐句字幕，左键单词跳播，右键加入生词本")
        self.reading_size = 16
        self.query = ""
        self.transcript = TranscriptModel(self)
        self.cards = CardDelegate(self)
        self.setModel(self.transcript)
        self.setItemDelegate(self.cards)
        self.item_for_row: dict[int, int] = {}
        self.current_row = self.current_word = self.hovered_item = -1
        self.hovered_word = (-1, -1)
        self.saved_words: set[str] = set()
        self.bookmark_positions: set[int] = set()
        self.translations: list[str] = []
        self.show_translation = True
        self.edit_pauses = False
        self.word_click_gesture = (Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
        self.single_word_click = False

    def viewportEvent(self, event) -> bool:
        handled = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize and event.oldSize().width() != event.size().width():
            # QListView keeps cached row positions after width changes, even when
            # the delegate already reports the new wrapped height.
            self.scheduleDelayedItemsLayout()
        return handled

    def replace(self, segments, *, source_text: bool = False) -> None:
        self.current_row = self.current_word = self.hovered_item = -1
        self.hovered_word = (-1, -1)
        self.translations = []
        blocks = (
            [ReadingBlock(row) for row in range(len(segments))] if source_text else reading_blocks(segments)
        )
        self.item_for_row = {
            row: index for index, block in enumerate(blocks) for row in (block.primary, *block.spoken)
        }
        self.cards.lane.cache_clear()
        self.cards._layout.cache_clear()
        self.transcript.replace(segments, blocks)
        self.scrollToTop()

    def translation_at(self, row: int) -> str:
        return self.translations[row] if self.show_translation and row < len(self.translations) else ""

    def set_reading_size(self, points: int) -> None:
        size = min(23, max(12, int(points)))
        if self.reading_size != size:
            self.reading_size = size
            self.cards.set_reading_size(size)
            self._relayout()

    def set_query(self, query: str) -> None:
        if self.query != query:
            self.query = query
            self.viewport().update()

    def reveal_row(self, row: int) -> None:
        if row in self.item_for_row:
            index = self.transcript.index(self.item_for_row[row], 0)
            self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def set_translations(self, translations: list[str]) -> None:
        self.translations = translations
        self._relayout()

    def set_translation_visible(self, visible: bool) -> None:
        self.show_translation = visible
        self._relayout()

    def _relayout(self) -> None:
        self.doItemsLayout()
        if self.current_row >= 0:
            self.scrollTo(self.transcript.index(self.item_for_row[self.current_row], 0))
        self.viewport().update()

    def highlight(self, row: int, column: int, follow: bool) -> None:
        if (row, column) == (self.current_row, self.current_word):
            return
        previous, current = self.item_for_row.get(self.current_row, -1), self.item_for_row.get(row, -1)
        self.current_row, self.current_word = row, column
        self._redraw_items(previous, current)
        if follow and current >= 0:
            index = self.transcript.index(current, 0)
            item = self.visualRect(index)
            viewport = self.viewport().rect()
            if item.height() > viewport.height() and column >= 0:
                word = self.cards.word_rect(current, item.width(), row, column).translated(item.topLeft())
                if word.isValid() and not viewport.contains(word.toAlignedRect()):
                    bar = self.verticalScrollBar()
                    bar.setValue(bar.value() + round(word.center().y()) - viewport.height() // 2)
            elif current != previous and not viewport.contains(item):
                self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _redraw_items(self, *items: int) -> None:
        for item in set(items):
            if item >= 0:
                self.viewport().update(self.visualRect(self.transcript.index(item, 0)))

    def mouseMoveEvent(self, event) -> None:
        index = self.indexAt(event.position().toPoint())
        old = self.hovered_item
        self.hovered_item = index.row()
        rect = self.visualRect(index)
        self.hovered_word = (
            self.cards.word_at(index.row(), rect.width(), event.position() - rect.topLeft())
            if index.isValid()
            else (-1, -1)
        )
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if index.isValid() else Qt.CursorShape.ArrowCursor
        )
        self._redraw_items(old, self.hovered_item)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        old, self.hovered_item = self.hovered_item, -1
        self.hovered_word = (-1, -1)
        self._redraw_items(old)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        index = self.indexAt(event.position().toPoint())
        if index.isValid():
            rect = self.visualRect(index)
            point = event.position() - rect.topLeft()
            block = self.transcript.blocks[index.row()]
            row, column = self.cards.word_at(index.row(), rect.width(), point)
            gesture = event.button(), event.modifiers() & MODIFIER_MASK
            if column >= 0 and gesture == self.word_click_gesture:
                signal = self.play_word if self.single_word_click else self.audition_word
                signal.emit(row, column)
                event.accept()
                return
            if event.button() == Qt.MouseButton.LeftButton:
                if self.cards.bookmark_at(rect.width(), point):
                    self.bookmark_segment.emit(block.primary)
                elif column < 0:
                    self.play_segment.emit(block.primary)
                elif self.edit_pauses:
                    self.pause_requested.emit(row, column)
                elif self.single_word_click:
                    self.audition_word.emit(row, column)
                else:
                    self.play_word.emit(row, column)
                event.accept()
                return
            if event.button() == Qt.MouseButton.RightButton and column >= 0:
                self.save_word.emit(row, column)
                event.accept()
                return
        super().mouseReleaseEvent(event)
