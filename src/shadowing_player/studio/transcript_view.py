from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyledItemDelegate

from shadowing_player.studio.library import vocabulary_word
from shadowing_player.studio.theme import icon


WRAP = Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere


def clock(ms: int) -> str:
    minutes, seconds = divmod(max(0, ms) // 1_000, 60)
    return f"{minutes:02d}:{seconds:02d}"


class TranscriptModel(QAbstractListModel):
    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.segments = []

    def replace(self, segments) -> None:
        self.beginResetModel()
        self.segments = segments
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.segments)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return self.segments[index.row()].text
        return None


class CardDelegate(QStyledItemDelegate):
    def __init__(self, view) -> None:
        super().__init__(view)
        self.view = view
        self.word_font = QFont("Georgia")
        self.word_font.setPixelSize(20)
        self.word_metrics = QFontMetricsF(self.word_font)
        self.meta_font = QFont("Consolas")
        self.meta_font.setPixelSize(12)
        self.translation_font = QFont("Microsoft YaHei UI")
        self.translation_font.setPixelSize(15)
        self.translation_metrics = QFontMetricsF(self.translation_font)
        self.bookmark_icon = icon("bookmark", "#5a6f60", 16)
        self.saved_icon = icon("bookmarked", "#356d4c", 16)

    @lru_cache(maxsize=1024)
    def word_boxes(self, width: int, words: tuple[str, ...]):
        boxes = []
        x, y = 18.0, 37.0
        spacing = self.word_metrics.horizontalAdvance(" ") + 2.0
        for word in words:
            advance = self.word_metrics.horizontalAdvance(word)
            if x + advance > width - 18 and x > 18:
                x, y = 18.0, y + 31
            boxes.append((x, y, advance))
            x += advance + spacing
        return boxes, round(y + 35)

    def geometry(self, row: int, width: int):
        segment = self.view.transcript.segments[row]
        boxes, height = self.word_boxes(width, tuple(word.text for word in segment.words))
        translation = self.view.translation_at(row)
        return boxes, height + self.translation_height(width, translation)

    @lru_cache(maxsize=1024)
    def translation_height(self, width: int, text: str) -> int:
        if not text:
            return 0
        bounds = self.translation_metrics.boundingRect(QRectF(0, 0, max(20, width - 36), 2000),
                                                       int(WRAP), text)
        return round(bounds.height()) + 9

    @staticmethod
    def bookmark_at(width: int, point: QPointF) -> bool:
        return QRectF(width - 42, 5, 38, 31).contains(point)

    def sizeHint(self, option, index):
        width = self.view.viewport().width()
        _, height = self.geometry(index.row(), width)
        return QSize(width, height)

    def word_at(self, row: int, width: int, point: QPointF) -> int:
        boxes, _ = self.geometry(row, width)
        for index, (x, y, advance) in enumerate(boxes):
            if QRectF(x - 2, y - 3, advance + 4, 30).contains(point):
                return index
        return -1

    def paint(self, painter: QPainter, option, index) -> None:
        row = index.row()
        segment = self.view.transcript.segments[row]
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(option.rect.topLeft())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = option.rect.width()
        boxes, height = self.geometry(row, width)
        active = row == self.view.current_row
        painter.setBrush(QColor("#e7f0e3" if active else "#ffffff"))
        border = "#a4bba2" if active else "#dce4d9"
        if not active and row == self.view.hovered_row:
            border = "#a0b19f"
        painter.setPen(QPen(QColor(border), 1))
        painter.drawRoundedRect(QRectF(0.5, 1, width - 2, height - 8), 11, 11)
        if active:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#4e835c"))
            painter.drawRoundedRect(QRectF(1, 11, 3, height - 28), 1.5, 1.5)
        painter.setPen(QColor("#396145" if active else "#52695a"))
        painter.setFont(self.meta_font)
        painter.drawText(QPointF(18, 24), clock(segment.start_ms))
        painter.drawText(QPointF(width - 58, 24), "▶")
        bookmark = self.saved_icon if segment.start_ms in self.view.bookmark_positions else self.bookmark_icon
        bookmark.paint(painter, width - 30, 12, 16, 16)
        painter.setFont(self.word_font)
        for column, ((x, y, advance), word) in enumerate(zip(boxes, segment.words)):
            highlighted = active and column == self.view.current_word
            hovered = row == self.view.hovered_row and column == self.view.hovered_word
            if highlighted or hovered:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#aee3bc" if highlighted else "#e0eddf"))
                painter.drawRoundedRect(QRectF(x - 3, y - 3, advance + 6, 28), 5, 5)
            painter.setPen(QColor("#162d20" if highlighted else "#25312a"))
            painter.drawText(QPointF(x, y + self.word_metrics.ascent()), word.text)
            if vocabulary_word(word.text) in self.view.saved_words:
                painter.setPen(QPen(QColor("#579268"), 1))
                painter.drawLine(QPointF(x, y + 24), QPointF(x + advance, y + 24))
        translation = self.view.translation_at(row)
        if translation:
            available = self.translation_height(width, translation)
            painter.setPen(QColor("#4a5c4f"))
            painter.setFont(self.translation_font)
            painter.drawText(QRectF(18, height - available - 3, width - 36, available),
                             int(WRAP), translation)
        painter.restore()


class TranscriptView(QListView):
    play_segment = Signal(int)
    play_word = Signal(int, int)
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
        self.transcript = TranscriptModel(self)
        self.cards = CardDelegate(self)
        self.setModel(self.transcript)
        self.setItemDelegate(self.cards)
        self.current_row = self.current_word = -1
        self.hovered_row = self.hovered_word = -1
        self.saved_words: set[str] = set()
        self.bookmark_positions: set[int] = set()
        self.translations: list[str] = []
        self.show_translation = True

    def replace(self, segments) -> None:
        self.current_row = self.current_word = -1
        self.hovered_row = self.hovered_word = -1
        self.translations = []
        self.transcript.replace(segments)
        self.scrollToTop()

    def translation_at(self, row: int) -> str:
        if self.show_translation and row < len(self.translations):
            return self.translations[row]
        return ""

    def set_translations(self, translations: list[str]) -> None:
        self.translations = translations
        self._relayout()

    def set_translation_visible(self, visible: bool) -> None:
        self.show_translation = visible
        self._relayout()

    def _relayout(self) -> None:
        self.doItemsLayout()
        if self.current_row >= 0:
            self.scrollTo(self.transcript.index(self.current_row, 0))
        self.viewport().update()

    def highlight(self, row: int, column: int, follow: bool) -> None:
        previous = self.current_row
        if (row, column) == (previous, self.current_word):
            return
        self.current_row, self.current_word = row, column
        self._redraw_rows(previous, row)
        if follow and row >= 0 and row != previous:
            index = self.transcript.index(row, 0)
            if not self.viewport().rect().contains(self.visualRect(index)):
                self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _redraw_rows(self, *rows: int) -> None:
        for row in set(rows):
            if row >= 0:
                self.viewport().update(self.visualRect(self.transcript.index(row, 0)))

    def _hit(self, position: QPointF) -> tuple[int, int]:
        index = self.indexAt(position.toPoint())
        if not index.isValid():
            return -1, -1
        rect = self.visualRect(index)
        return index.row(), self.cards.word_at(index.row(), rect.width(), position - rect.topLeft())

    def mouseMoveEvent(self, event) -> None:
        old = self.hovered_row
        self.hovered_row, self.hovered_word = self._hit(event.position())
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if self.hovered_row >= 0
                                  else Qt.CursorShape.ArrowCursor)
        self._redraw_rows(old, self.hovered_row)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        old = self.hovered_row
        self.hovered_row = self.hovered_word = -1
        self._redraw_rows(old)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        row, column = self._hit(event.position())
        if event.button() == Qt.MouseButton.LeftButton and row >= 0:
            rect = self.visualRect(self.transcript.index(row, 0))
            if self.cards.bookmark_at(rect.width(), event.position() - rect.topLeft()):
                self.bookmark_segment.emit(row)
            elif column < 0:
                self.play_segment.emit(row)
            else:
                self.play_word.emit(row, column)
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton and column >= 0:
            self.save_word.emit(row, column)
            event.accept()
        else:
            super().mouseReleaseEvent(event)
