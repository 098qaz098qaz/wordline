from dataclasses import dataclass

from PySide6.QtCore import QPointF, Qt, QRectF
from PySide6.QtWidgets import QComboBox
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF


@dataclass(frozen=True)
class Colors:
    base: str
    surface: str
    ink: str
    muted: str
    accent: str
    rule: str
    soft: str
    word: str
    button: str


LIGHT = Colors(
    "#f4f7f7", "#ffffff", "#182f34", "#60767b", "#08796d", "#dfe9e8", "#e1f4ee", "#9eead7", "#08786b"
)
DARK = Colors("#111c21", "#19292e", "#eaf6f4", "#a4bdbf", "#78dec8", "#30464b", "#233f40", "#246457", "#127768")
INK, MUTED, ACCENT = LIGHT.ink, LIGHT.muted, LIGHT.accent


def colors(widget) -> Colors:
    while widget is not None:
        state = widget.property("night")
        if state is not None:
            return DARK if state else LIGHT
        widget = widget.parentWidget()
    return LIGHT


def stylesheet(c: Colors) -> str:
    rail = "#101e23" if c is DARK else "#f9fbfb"
    return f"""
QMainWindow, QDialog, QWidget#root {{ background: {c.base}; }}
QWidget {{ color: {c.ink}; font: 13px 'Microsoft YaHei UI'; selection-background-color: {c.word};
    selection-color: {c.ink}; }}
QFrame#rail {{ background: {rail}; border-right: 1px solid {c.rule}; }}
QFrame#footer {{ background: {c.surface}; border-top: 1px solid {c.rule}; }}
QFrame#reading, QFrame#sheet {{ background: {c.surface}; border: 1px solid {c.rule}; border-radius: 16px; }}
QFrame#drawer {{ background: {c.surface}; border-left: 1px solid {c.rule}; }}
QFrame#rule {{ background:{c.rule}; border:none; }}
QLabel#brand {{ font-size: 21px; font-weight: 700; }}
QLabel#title {{ font-size: 21px; font-weight: 700; }}
QLabel#section {{ font-size: 17px; font-weight: 700; }}
QLabel#muted, QLabel#status, QCheckBox {{ color: {c.muted}; }}
QLabel#minor {{ color: {c.muted}; font-size:12px; }}
QLabel#eyebrow {{ font: bold 10px 'Segoe UI'; color:{c.accent}; letter-spacing: 2px; }}
QLabel#clock {{ color: {c.muted}; font: 12px 'Consolas'; }}
QLabel#badge {{ color: {c.accent}; background:{c.soft}; font: bold 11px 'Segoe UI'; border-radius:6px; padding:4px 8px; }}
QLabel#error {{ color: {"#ffa992" if c is DARK else "#aa4432"}; }}
QLabel#toast {{ color: white; background: #124b49; font-size:13px; padding:9px 16px; border-radius:10px; }}
QPushButton, QComboBox, QDoubleSpinBox, QSpinBox, QLineEdit, QPlainTextEdit {{
    background: {c.surface}; border: 1px solid {c.rule}; border-radius: 8px;
    min-height: 30px; padding: 1px 10px; }}
QPushButton {{ font-weight:500; }}
QPushButton#quiet, QPushButton#flat {{ background: transparent; border-color: transparent; padding:1px 6px; }}
QPushButton#quiet {{color:{c.muted};}}
QPushButton#nav {{ background: transparent; text-align: left; padding:4px 11px; border:0; border-radius:9px;
    font-size:14px; color:{c.muted}; }}
QPushButton#nav[folded="true"] {{ text-align: center; padding:4px 0; }}
QPushButton#nav:checked {{ color:{c.accent}; font-weight:700; background:{c.soft}; }}
QPushButton#nav:hover, QPushButton:hover, QPushButton#quiet:hover, QPushButton#flat:hover,
QPushButton:checked, QPushButton#flat:checked, QPushButton#quiet:checked {{ background:{c.soft}; color:{c.accent}; border-color:transparent; }}
QPushButton:pressed {{ background:{c.rule}; }}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border-color: {c.accent}; }}
QPushButton:disabled {{ color: {c.muted}; background: {c.base}; }}
QPushButton#primary, QPushButton#transport {{ background: {c.button}; color: white; border:0; font-weight:600; }}
QPushButton#transport {{ border-radius: 22px; min-width:44px; min-height:44px; max-height:44px; padding:0; }}
QPushButton#begin {{ background:{c.button}; color:white; border:0; font-weight:600; min-height:38px; padding:0 17px; border-radius:10px; }}
QPushButton#begin:hover {{background:#0b9181;}}
QListWidget#collections::item {{padding: 2px 8px; border-radius:7px;}}
QListWidget#collections::item:selected {{background:{c.base};color:{c.ink};}}
QPushButton#primary:hover, QPushButton#transport:hover {{ background:#0b9181; }}
QPushButton#primary:disabled {{background:{c.rule}; color:{c.muted};}}
QPushButton::menu-indicator {{ image:none; width:0px; }}
QTabBar {{ background: {c.base}; border-radius: 9px; }}
QTabBar::tab {{ background: transparent; margin:3px; color:{c.muted}; padding:5px 13px; border:1px solid transparent; border-radius:7px; }}
QTabBar::tab:selected {{ background:{c.surface}; border-color:{c.rule}; color:{c.accent}; font-weight:700; }}
QTabBar::tab:hover:!selected {{ background:{c.soft}; }}
QSlider::groove:horizontal {{ height: 4px; background: {c.rule}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; background: {c.accent}; }}
QScrollArea, QListView, QTextBrowser {{ background: transparent; border: none; outline: 0; }}
QListWidget::item {{ padding: 10px 6px; border-radius:7px; }}
QListWidget::item:hover {{background:{c.base};}}
QListWidget::item:selected, QComboBox QAbstractItemView::item:selected {{background:{c.soft}; color:{c.accent};}}
QComboBox QAbstractItemView, QMenu {{ background:{c.surface}; border:1px solid {c.rule}; padding:5px; color:{c.ink}; selection-background-color:{c.soft}; selection-color:{c.accent}; }}
QMenu::item {{padding:8px 20px; border-radius:6px;}}
QMenu::item:selected {{background:{c.soft}; color:{c.accent};}}
QMenu::separator {{height:1px; margin:5px 8px; background:{c.rule};}}
QScrollBar:vertical {{ background: transparent; width: 7px; }}
QScrollBar::handle:vertical {{ background: {c.rule}; min-height: 25px; border-radius: 3px; }}
QScrollBar::handle:vertical:hover {{background:{c.muted};}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QProgressBar {{ border:0; background:{c.rule}; border-radius:2px; }}
QProgressBar::chunk {{ background:{c.accent}; border-radius:2px; }}
QLabel#seekPreview {{ background:{c.button}; color:white; border-radius:5px; font:12px Consolas; padding:4px 8px; }}
QToolTip {{ background:{c.surface}; color:{c.ink}; border:1px solid {c.rule}; padding:4px; }}
"""


_STROKES = {
    "home": "M2 9 10 2 18 9V17Q18 18 17 18H12V12H8V18H3Q2 18 2 17Z",
    "headphones": "M2 13V10A8 8 0 0 1 18 10V14 M2 11H6V17H4Q2 17 2 15Z M18 11H14V17H16Q18 17 18 15Z",
    "pen": "M3 14 14 3Q15 2 16 3L17 4Q18 5 17 6L6 17 2 18Z M12 5 15 8M11 17H18",
    "key": "M3 4H17Q19 4 19 6V14Q19 16 17 16H3Q1 16 1 14V6Q1 4 3 4Z M5 8h.3 M8 8h.3M11 8h.3M14 8h.3M6 12H14",
    "bars": "M3 9V11M6.5 5V15M10 2V18M13.5 6V14M17 8V12",
    "sun": "M14 10A4 4 0 1 0 6 10A4 4 0 1 0 14 10 M10 1V3M10 17V19M1 10H3M17 10H19M4 4 5 5M15 15 16 16M4 16 5 15M15 5 16 4",
    "moon": "M17 13A8 8 0 0 1 7 3A8 8 0 1 0 17 13Z",
    "add": "M3 10H17 M10 3V17",
    "search": "M14 8.5A5.8 5.8 0 1 0 2.4 8.5A5.8 5.8 0 1 0 14 8.5 M12.5 12.5 18 18",
    "back": "M12 5 7 10 12 15",
    "forward": "M8 5 13 10 8 15",
    "expand": "M2 7V3H7 M13 3H18V7 M2 13V17H7M13 17H18V13",
    "collapse": "M7 3V7H2 M13 3V7H18 M7 17V13H2 M13 17V13H18",
    "close": "M5 5 15 15M5 15 15 5",
    "sidebar": "M4 3H16Q18 3 18 5V15Q18 17 16 17H4Q2 17 2 15V5Q2 3 4 3Z M8 3V17",
    "save": "M10 2V13 M6 9 10 13 14 9 M3 13V17H17V13",
    "repeat": "M3 9V7Q3 5 5 5H17M14 2 17 5 14 8 M17 11V13Q17 15 15 15H3M6 12 3 15 6 18",
    "replay": "M3 8A7 7 0 1 1 3 13 M3 3V8H8",
    "jump": "M17 8A7 7 0 1 0 17 13 M17 3V8H12",
    "clock": "M18 10A8 8 0 1 1 2 10A8 8 0 1 1 18 10 M10 5V10L13 12",
    "more": "M4 10H4.6 M9.8 10H10.4 M15.6 10H16.2",
    "audio": "M8 14V5L17 3V12M8 9 17 7M8 14A3 2.5 0 1 1 2 14A3 2.5 0 1 1 8 14M17 12A3 2.5 0 1 1 11 12A3 2.5 0 1 1 17 12",
    "video": "M2 5H13V15H2ZM13 9 18 6V14L13 11",
    "check": "M3 10 8 15 17 5",
    "chart": "M3 17V11 M8 17V5 M13 17V8 M18 17V2",
    "file": "M4 2H12L16 6V18H4Z M11 2V7H16M7 10H13M7 14H12",
    "tune": "M2 6H6M10 6H18M2 14H11M15 14H18M10 6A2 2 0 1 1 6 6A2 2 0 1 1 10 6M15 14A2 2 0 1 1 11 14A2 2 0 1 1 15 14",
    "eye": "M1 10Q10 -3 19 10Q10 23 1 10 M13 10A3 3 0 1 0 7 10A3 3 0 1 0 13 10",
}


def icon(name: str, color: str = INK, size: int = 18) -> QIcon:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.scale(size / 20, size / 20)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor(color)
    painter.setPen(QPen(ink, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def polygon(points):
        return QPolygonF([QPointF(x, y) for x, y in points])

    if name in _STROKES:
        from PySide6.QtSvg import QSvgRenderer

        path = _STROKES[name]
        weight = 2.3 if name == "more" else 1.55
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
            f'<path fill="none" stroke="{color}" stroke-width="{weight}" '
            f'stroke-linecap="round" stroke-linejoin="round" d="{path}"/></svg>'
        )
        QSvgRenderer(svg.encode()).render(painter, QRectF(0, 0, 20, 20))
    match name:
        case "brand":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#90dfc4"))
            painter.drawRoundedRect(0, 0, 20, 20, 4, 4)
            painter.setPen(QPen(QColor("#154737"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for x, half_height in ((5, 2), (8.3, 4.5), (11.7, 5.5), (15, 2.8)):
                painter.drawLine(QPointF(x, 10 - half_height), QPointF(x, 10 + half_height))
        case "play" | "pause":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            if name == "play":
                painter.drawPolygon(polygon([(6, 3.5), (16.5, 10), (6, 16.5)]))
            else:
                painter.drawRoundedRect(5, 4, 3, 12, 1, 1)
                painter.drawRoundedRect(12, 4, 3, 12, 1, 1)
        case "next" | "previous":
            if name == "previous":
                painter.translate(20, 0)
                painter.scale(-1, 1)
            painter.drawPolygon(polygon([(4, 4.5), (13, 10), (4, 15.5)]))
            painter.drawLine(16, 5, 16, 15)
        case "folder":
            painter.drawPolygon(polygon([(2.5, 5), (8, 5), (10, 7), (17, 7), (17, 15.5), (2.5, 15.5)]))
        case "queue":
            for y in (5, 10, 15):
                painter.drawLine(7, y, 17, y)
                painter.drawPoint(3, y)
        case "sound" | "mute":
            painter.drawPolygon(polygon([(2, 8), (5, 8), (9, 4), (9, 16), (5, 12), (2, 12)]))
            if name == "sound":
                painter.drawArc(7, 5, 7, 10, -60 * 16, 120 * 16)
                painter.drawArc(5, 2, 13, 16, -50 * 16, 100 * 16)
            else:
                painter.drawLine(13, 8, 17, 12)
                painter.drawLine(17, 8, 13, 12)
        case "book":
            painter.drawPolyline(
                polygon(
                    [
                        (6, 16),
                        (3, 15),
                        (3, 4),
                        (7, 4),
                        (10, 6),
                        (13, 4),
                        (17, 4),
                        (17, 15),
                        (13, 15),
                        (10, 17),
                        (6, 15),
                    ]
                )
            )
            painter.drawLine(10, 6, 10, 17)
        case "bookmark" | "bookmarked":
            if name == "bookmarked":
                painter.setBrush(ink)
            painter.drawPolygon(polygon([(5, 3), (15, 3), (15, 17), (10, 13), (5, 17)]))
    painter.end()
    return QIcon(pixmap)


class Picker(QComboBox):
    def __init__(self):
        super().__init__()
        self.setStyleSheet("QComboBox::drop-down { border: none; width: 22px; }")

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colors(self).muted), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x, y = self.width() - 14, self.height() // 2
        painter.drawLine(x - 4, y - 2, x, y + 2)
        painter.drawLine(x, y + 2, x + 4, y - 2)
        painter.end()
