"""Local, scalable artwork for the listening desk."""

from functools import lru_cache
from random import Random

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QLinearGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

from .theme import DARK, colors


@lru_cache(maxsize=6)
def _landscape(night, palette=0):
    """An illustrated headland, rendered once per palette at high DPI."""
    sky, mist, sun, sea, deep, far, mid, rock, black, foam = (
        (
            "#173746",
            "#34606c",
            "#ffedbf",
            "#36707b",
            "#193f55",
            "#35606b",
            "#295265",
            "#214656",
            "#112e3d",
            "#98d1c6",
        )
        if night
        else [
            (
                "#9fdcdb",
                "#fff8df",
                "#ffad73",
                "#68c5bf",
                "#208d91",
                "#a1cebf",
                "#69afaa",
                "#247675",
                "#114751",
                "#fffeec",
            ),
            (
                "#efb695",
                "#ffe5bf",
                "#fff4bf",
                "#e29e7a",
                "#975667",
                "#dc9c80",
                "#b3706b",
                "#85495b",
                "#522d45",
                "#ffeed3",
            ),
            (
                "#b5c6f2",
                "#feebfa",
                "#ffc083",
                "#91b2da",
                "#496eab",
                "#bbbde0",
                "#8e9cce",
                "#58699d",
                "#334073",
                "#fff5fb",
            ),
        ][palette]
    )
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 280">
    <defs>
    <linearGradient id="sky" x2="0" y2="1"><stop stop-color="{sky}"/><stop offset="1" stop-color="{mist}"/></linearGradient>
    <linearGradient id="sea" x2=".1" y2="1"><stop stop-color="{sea}"/><stop offset="1" stop-color="{deep}"/></linearGradient>
    </defs>
    <rect width="760" height="190" fill="url(#sky)"/>
    <circle cx="415" cy="102" r="48" fill="{sun}"/>
    <circle cx="415" cy="102" r="56" opacity=".35" fill="none" stroke="{foam}"/>
    <path fill="{foam}" opacity=".65" d="M60 72q18-5 32-4q1-8 23-7q30-21 56-4q18 0 19 6l48 6-44 2-38 2z
        M348 88q8-3 28-3q9-10 27 0l51 4z M577 44l40-6q16-16 37-6q18-2 26 5l60 5z M246 39l105-3-31 4z"/>
    <path fill="{far}" d="M0 106L63 94 90 103 110 100 175 125 192 124 228 138 270 136 300 148 350 155 382 166 469 167 530 142 571 136 610 125 670 129 741 94 760 90V181H0Z"/>
    <path fill="{mid}" d="M0 140L61 121 119 138 169 145 212 159 270 165 291 171 458 172 510 161 578 161 652 134 760 120V184H0Z"/>
    <rect y="174" width="760" height="106" fill="url(#sea)"/>
    <path fill="none" stroke="{black}" stroke-linecap="round" stroke-width="2"
        d="M290 70q8-1 12 5q3-10 15-12 M259 90q5-2 10 2q1-6 10-7 M312 100q6-2 10 2q3-6 9-6 M476 52q6-2 10 2q2-7 10-7"/>
    """
    r = Random(281)
    for i in range(255):
        y = r.randrange(175, 280)
        x = r.randrange(0, 760) if i < 195 else 415 + r.randint(-30, 30)
        span = r.randint(4, 75 if i < 195 else 38)
        tint = (foam if i % 4 else mid) if i < 195 else "#ffe4af"
        opacity = r.choice((0.18, 0.28, 0.5, 0.65))
        svg += (
            f'<path d="M{x - span // 2} {y}l{span} -.7 -{span // 2} 1.5Z" fill="{tint}" opacity="{opacity}"/>'
        )
    svg += f"""
    <g fill="{foam}"><path d="M329 153v43h-24z M332 163v33h12z"/>
    <path d="M300 199h49l-8 6h-33z" fill="{black}"/></g>
    <path fill="{rock}" d="M435 229l34-6 12-12 37-5 14-18 36-9 35-10 49 11 24-2 30-25 54-17V260z"/>
    <path fill="{black}" d="M385 280l53-11 40-20 37-6 17-12 19-7 24-20 21-5 28-18 29 6 37-19 31-1 39-12V280Z"/>
    <path fill="{mid}" d="M435 229l35-8 11-11 39-6 13-18 71-20 31 12-41-2-28 10-25 6-10 17-42 6-13 10z"/>
    <path fill="{rock}" d="M448 265l42-18 39-13 25-15 29-19 36-6 16-10 47-5 37-12 41-6v7l-24 6-37 17-51 5-23 14-24 24-43 6-39 22z"/>
    <g transform="translate(601 40)">
    <path fill="#fff8dd" d="M-10 38H10L19 136H-19Z"/>
    <path fill="#ef704b" d="M-10 38H10L12 58H-12Z M-14 79H14L16 98H-16Z M-18 119H18L19 136H-19Z"/>
    <path fill="#102e40" opacity=".21" d="M1 38H10L19 136H5Z"/>
    <path fill="{black}" d="M-16 33H16V39H-16Z M-9 33V13H9V33Z M-13 13 0 4 13 13Z
        M-4 64h4v8h-4z M-4 106h4v8h-4z M-3 126h6v10h-6z"/>
    <path fill="#ffd77b" d="M-6 17H-1V28H-6Z M2 17H6V28H2Z"/>
    <path fill="none" stroke="{black}" stroke-width="1.5" d="M0 -3V6 M-15 34V26H15V34M-12 26V34M12 26V34"/>
    <path fill="#fff6da" d="M18 119H48V139H18Z"/>
    <path fill="#d76446" d="M15 121 21 110H43L51 121Z"/>
    <path fill="{black}" d="M25 125h5v7h-5z M36 125h5v14h-5z"/>
    </g>"""
    for i in range(58):
        x = r.randint(662, 770)
        y = 200 - (x - 650) * 0.33 + r.randint(-4, 10)
        h = r.randint(17, 58)
        shade = black if i % 3 else rock
        svg += f'<path fill="{shade}" d="M{x} {y - h}l-7 {h}h14z"/>'
    for i in range(160):
        x = r.randint(452, 770)
        y = 282 - (x - 452) * 0.35 + r.randint(0, 58)
        svg += f'<path stroke="{mid}" opacity=".6" d="M{x} {y}l{r.randrange(3, 20)} -4"/>'
    svg += "</svg>"
    pix = QPixmap(1520, 560)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    return pix


class Headland(QWidget):
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 18, 18)
        p.setClipPath(clip)
        w, h = self.width(), self.height()
        night = colors(self) == DARK
        bg = QColor("#203d43" if night else "#def3ee")
        p.fillRect(self.rect(), bg)
        width = max(h * 2.7, w * 0.74)
        p.drawPixmap(QRectF(w - width, 0, width, h), _landscape(night), QRectF(0, 0, 1520, 560))
        fade = QLinearGradient(0, 0, w, 0)
        fade.setColorAt(0.32, bg)
        bg.setAlpha(210)
        fade.setColorAt(0.44, bg)
        bg.setAlpha(0)
        fade.setColorAt(0.67, bg)
        p.fillRect(self.rect(), fade)


def cover_art(index: int, size=40):
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    pix.setDevicePixelRatio(2)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    shape = QPainterPath()
    shape.addRoundedRect(QRectF(0, 0, size, size), 9, 9)
    p.setClipPath(shape)
    p.drawPixmap(
        QRectF(0, 0, size, size), _landscape(False, index % 3), QRectF([883, 450, 555][index % 3], 0, 560, 560)
    )
    p.end()
    return pix
