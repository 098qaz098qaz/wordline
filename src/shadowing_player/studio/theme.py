from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF


STYLE = """
QMainWindow, QDialog { background: #f2f3ee; color: #222d27; }
QWidget { color: #222d27; font: 13px 'Microsoft YaHei UI'; }
QWidget#topbar { background: #fcfdf9; border-bottom: 1px solid #dce3d9; }
QFrame#panel { background: #fcfdf9; border: 1px solid #dce3d9; border-radius: 15px; }
QLabel#brand { font-size: 20px; font-weight: 700; }
QLabel#title { font-size: 22px; font-weight: 700; }
QLabel#section { font-size: 18px; font-weight: 700; }
QLabel#muted, QLabel#status { color: #536358; }
QLabel#clock { color: #435348; font-family: 'Consolas'; }
QLabel#error { color: #9a332b; }
QLabel#toast { color: #226641; }
QPushButton, QDoubleSpinBox {
    background: #f2f5ee; border: 1px solid #d5dfd3; border-radius: 8px;
    min-height: 32px; padding: 1px 10px; color: #26382c;
}
QPushButton:hover { background: #e5eee0; border-color: #93aa95; }
QPushButton:focus, QDoubleSpinBox:focus, QCheckBox:focus { border: 1px solid #407954; }
QPushButton:pressed { background: #cfdfce; }
QPushButton:disabled { color: #78847a; background: #eef1eb; }
QPushButton#primary { background: #275e44; color: #ffffff; border-color: #275e44; font-weight: 700; }
QPushButton#primary:hover { background: #347653; }
QPushButton#primary:disabled { background: #e1e8dd; border-color: #d2dbd0; color: #78847a; }
QPushButton#emptyScreen {
    background: #edf2e9; border: 1px dashed #a7baaa; border-radius: 12px;
    font-size: 17px; color: #345642; padding: 20px;
}
QPushButton#emptyScreen:hover { background: #e2ede0; }
QTabBar::tab { background: #edf2e9; color: #526257; padding: 8px 11px; margin: 0 2px;
    border: 1px solid transparent; border-radius: 7px; }
QTabBar::tab:selected { background: #dcebdc; color: #214e36; font-weight: 700; }
QTabBar::tab:hover { border-color: #94aa96; }
QCheckBox { spacing: 6px; color: #3d5144; }
QSlider::groove:horizontal { height: 4px; background: #dce4da; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #629979; border-radius: 2px; }
QSlider::handle:horizontal { width: 12px; height: 12px; margin: -4px 0;
    border-radius: 6px; background: #275e44; }
QListView { background: transparent; border: 0; outline: 0; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }
QScrollBar::handle:vertical { background: #aab8a9; min-height: 26px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QProgressBar { color: transparent; border: 0; background: #dce6da; border-radius: 2px; }
QProgressBar::chunk { border-radius: 2px; background: #59906c; }
QToolTip { background: #f7faf4; color: #283d2e; border: 1px solid #9aab9b; padding: 5px; }
"""


def icon(name: str, color: str = "#315941", size: int = 18) -> QIcon:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.scale(size / 20, size / 20)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor(color)
    painter.setPen(QPen(ink, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin))

    def polygon(points):
        return QPolygonF([QPointF(x, y) for x, y in points])

    match name:
        case "brand":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#8be3c8"))
            painter.drawRoundedRect(0, 0, 20, 20, 5, 5)
            painter.setPen(QPen(QColor("#173c34"), 1.5, Qt.PenStyle.SolidLine,
                               Qt.PenCapStyle.RoundCap))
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
        case "book":
            painter.drawPolyline(polygon([(6, 16), (3, 15), (3, 4), (7, 4), (10, 6), (13, 4),
                                          (17, 4), (17, 15), (13, 15), (10, 17), (6, 15)]))
            painter.drawLine(10, 6, 10, 17)
        case "bookmark" | "bookmarked":
            if name == "bookmarked":
                painter.setBrush(ink)
            painter.drawPolygon(polygon([(5, 3), (15, 3), (15, 17), (10, 13), (5, 17)]))
    painter.end()
    return QIcon(pixmap)
