"""Focused, centered passage with playable context on both sides."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QLabel

from shadowing_player.studio.full_transcript import FullTranscriptView
from shadowing_player.studio.theme import colors
from shadowing_player.studio.transcript_view import clock


class FocusView(FullTranscriptView):
    show_margin_times = False

    def __init__(self, transcript) -> None:
        self.transcript = transcript
        self.block_index = 0
        self.compact = False
        super().__init__()
        self.pinned_time = QLabel(self)
        self.pinned_time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pinned_time.hide()
        self._layout_key = None
        self.setAccessibleName("跟读聚焦，左键点词播放，右键收藏单词")
        self.setMinimumHeight(80)
        self.document().documentLayout().documentSizeChanged.connect(
            lambda size: self.setMaximumHeight(max(80, round(size.height()) + self.viewportMargins().top() + 8))
        )

    def replace(self, segments, *, source_text=False) -> None:
        self.block_index = 0
        super().replace(segments, source_text=source_text)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if parent := self.parentWidget():
            parent.installEventFilter(self)
        self._fit()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._fit()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        # The view has a content-dependent maximum height. Its parent reports
        # how much space is actually available when the window grows again.
        available = self.parentWidget().height() if self.parentWidget() else 0
        key = self.width(), available
        if key != self._layout_key:
            self._layout_key = key
            self._render()

    def highlight(self, row: int, column: int, *, follow: bool) -> None:
        index = self.transcript.item_for_row.get(row, 0)
        if self.block_index != index:
            self.block_index = index
            self.active = (row, column)
            self._render()
            if follow:
                self.scroll_to_active()
        else:
            super().highlight(row, column, follow=follow)

    def current_row(self) -> int:
        blocks = self.transcript.transcript.blocks
        return blocks[self.block_index].primary if self.block_index < len(blocks) else -1

    def _render(self) -> None:
        available = self.parentWidget().height() if self.parentWidget() else 0
        self.compact = self.width() < 490 or 0 < available < 360
        self._render_pass()
        if not self.compact and available and self.document().size().height() > (available - 75) * 12 / 14:
            self.compact = True
            self._render_pass()

    def _render_pass(self) -> None:
        self._reset_document()
        doc = self.document()
        cursor = QTextCursor(doc)
        c = colors(self)

        def line(size, color, margin=0, *, serif=False, mono=False, height=134):
            block = QTextBlockFormat()
            block.setTopMargin(margin)
            block.setAlignment(Qt.AlignmentFlag.AlignCenter)
            block.setLineHeight(height, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            fmt = QTextCharFormat()
            family = "Georgia" if serif else "Consolas" if mono else "Microsoft YaHei UI"
            fmt.setFontFamilies([family, "Microsoft YaHei UI"])
            fmt.setFontPointSize(size)
            if mono:
                fmt.setFontWeight(QFont.Weight.DemiBold)
            fmt.setForeground(QColor(color))
            if cursor.atStart():
                cursor.setBlockFormat(block)
            else:
                cursor.insertBlock(block, fmt)
            return fmt

        blocks = self.transcript.transcript.blocks
        if not self.segments or self.block_index >= len(blocks):
            if hasattr(self, "pinned_time"):
                self.pinned_time.hide()
                self.setViewportMargins(0, 0, 0, 0)
            cursor.insertText("等待字幕", line(14, c.muted))
            return
        cursor.beginEditBlock()
        index = self.block_index
        block = blocks[index]
        cue = self.segments[block.primary]
        context_size = min(13, max(11, self.reading_size * 0.73))
        previous = index > 0 and not self.compact
        if previous:
            self._insert_cue(
                cursor,
                blocks[index - 1].primary,
                line(context_size, c.muted, height=124),
                strip=True,
                excerpt=-84,
            )
        end = self.segments[block.spoken[-1]].end_ms if block.spoken else cue.end_ms
        marker = f"{index + 1:02d} / {len(blocks):02d}   ·   {clock(cue.start_ms)} – {clock(end)}"
        self.pinned_time.setVisible(self.compact)
        self.setViewportMargins(0, 22 if self.compact else 0, 0, 0)
        if self.compact:
            self.pinned_time.setGeometry(0, 0, self.width(), 22)
            self.pinned_time.setStyleSheet(f"font: bold 13px Consolas; color: {c.accent}")
            self.pinned_time.setText(marker)
            doc.setDocumentMargin(4)
            self._set_margins()
        else:
            cursor.insertText(marker, line(10, c.accent, 25 if previous else 0, mono=True, height=115))
        main_size = self.reading_size + (0 if self.compact else 6)
        self._insert_cue(
            cursor,
            block.primary,
            line(main_size, c.ink, 8, serif=True, height=117 if self.compact else 134),
            strip=True,
        )
        secondary_size = max(11.5, self.reading_size * 0.78)
        if self.compact:
            secondary_size = min(12.5, secondary_size)
        if block.spoken:
            for row in block.spoken:
                self._insert_cue(cursor, row, line(secondary_size, c.muted, 6), strip=True)
        elif translation := self._translation_at(block.primary):
            cursor.insertText(translation, line(secondary_size, c.muted, 8))
        if index + 1 < len(blocks) and not self.compact:
            self._insert_cue(
                cursor,
                blocks[index + 1].primary,
                line(context_size, c.muted, 25, height=124),
                strip=True,
                excerpt=84,
            )
        cursor.endEditBlock()
        self._paint_active()
        self.scroll_to_active()
