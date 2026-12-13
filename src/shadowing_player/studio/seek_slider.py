from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QLabel, QSlider

from shadowing_player.studio.theme import colors
from shadowing_player.studio.transcript_view import clock


class SeekSlider(QSlider):
    bookmark_requested = Signal(int)
    inset = 6

    def __init__(self, orientation: Qt.Orientation) -> None:
        super().__init__(orientation)
        self.markers: list[int] = []
        self.interval = None
        self.levels: tuple[float, ...] = ()
        self._outline = QPainterPath()
        self._outline_size = None
        self.hover_x: float | None = None
        self.time_preview: QLabel | None = None
        self.setMouseTracking(True)
        self.setAccessibleDescription("点击跳转，右键添加或移除时间标签")
        self.rangeChanged.connect(self._range_changed)

    def set_waveform(self, levels: tuple[float, ...]) -> None:
        self.levels = levels
        self._outline_size = None
        self.update()

    def _range_changed(self) -> None:
        if not self.maximum():
            self._clear_hover()
        self.update()

    def _track_width(self) -> int:
        return max(1, self.width() - 2 * self.inset)

    def _position_at(self, x: float) -> int:
        fraction = (x - self.inset) / self._track_width()
        return round(self.maximum() * min(1.0, max(0.0, fraction)))

    def _mark_x(self, position: int) -> float:
        return self.inset + position * self._track_width() / max(1, self.maximum())

    def _target_at(self, x: float) -> int:
        nearest = min(self.markers, key=lambda ms: abs(self._mark_x(ms) - x), default=None)
        if nearest is not None and abs(self._mark_x(nearest) - x) <= 5:
            return nearest
        return self._position_at(x)

    def _waveform_path(self, baseline: float) -> QPainterPath:
        if self._outline_size == self.size():
            return self._outline
        path = QPainterPath()
        pixels = self._track_width()
        count = len(self.levels)
        drawing = False
        if count:
            for pixel in range(pixels):
                start = pixel * count // pixels
                end = (pixel + 1) * count // pixels
                level = max(self.levels[start:max(start + 1, end)])
                x = self.inset + pixel + .5
                if level > 0:
                    if not drawing:
                        path.moveTo(x - .5, baseline)
                        drawing = True
                    path.lineTo(x, baseline - level * (baseline - 6))
                elif drawing:
                    path.lineTo(x - .5, baseline)
                    path.closeSubpath()
                    drawing = False
            if drawing:
                path.lineTo(self.inset + pixels, baseline)
                path.closeSubpath()
        self._outline, self._outline_size = path, self.size()
        return path

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        c = colors(self)
        width = self._track_width()
        baseline = self.height() - 9.0
        current = self._mark_x(self.sliderPosition())
        played = max(0, current - self.inset)
        p.setBrush(QColor(c.rule))
        p.drawRoundedRect(QRectF(self.inset, baseline - .75, width, 1.5), .75, .75)
        if self.maximum():
            outline = self._waveform_path(baseline)
            future = QColor(c.accent)
            future.setAlpha(95)
            p.fillPath(outline, future)
            p.save()
            p.setClipRect(QRectF(self.inset, 0, played, baseline))
            p.fillPath(outline, QColor(c.accent))
            p.restore()
            p.setBrush(QColor(c.accent))
            p.drawRoundedRect(QRectF(self.inset, baseline - .75, played, 1.5), .75, .75)
            if self.interval:
                left = self._mark_x(self.interval.start_ms)
                right = self._mark_x(self.interval.end_ms)
                p.drawRoundedRect(QRectF(left, baseline + 5, right - left, 2), 1, 1)
            for ms in self.markers:
                p.drawEllipse(QPointF(self._mark_x(ms), 4), 2, 2)
            if self.hover_x is not None:
                hover = self._mark_x(self._target_at(self.hover_x))
                p.drawRect(QRectF(hover - .5, 7, 1, baseline - 7))
            p.drawEllipse(QPointF(current, baseline), 4, 4)

    def _clear_hover(self) -> None:
        if self.hover_x is not None:
            self.hover_x = None
            if self.time_preview is not None:
                self.time_preview.hide()
            self.update()

    def _show_hover(self, x: float) -> None:
        if not self.maximum():
            return
        self.hover_x = x
        window = self.window()
        if self.time_preview is None:
            self.time_preview = QLabel(window)
            self.time_preview.setObjectName("seekPreview")
            self.time_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        preview = self.time_preview
        target = self._target_at(x)
        preview.setText(clock(target))
        preview.adjustSize()
        anchor = self.mapTo(window, QPoint(round(self._mark_x(target)), 0))
        left = max(0, min(window.width() - preview.width(), anchor.x() - preview.width() // 2))
        preview.move(left, max(0, anchor.y() - preview.height() - 2))
        preview.show()
        preview.raise_()
        self.update()

    def enterEvent(self, event) -> None:
        self._show_hover(event.position().x())
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._clear_hover()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._clear_hover()
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum():
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.setSliderDown(True)
            self.setSliderPosition(self._position_at(event.position().x()))
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        x = event.position().x()
        if self.isSliderDown():
            self.setSliderPosition(self._position_at(x))
        self._show_hover(x)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderPosition(self._target_at(event.position().x()))
            self.setSliderDown(False)
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton and self.maximum():
            self.bookmark_requested.emit(self._target_at(event.position().x()))
            event.accept()
        else:
            super().mouseReleaseEvent(event)
