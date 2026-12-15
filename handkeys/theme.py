"""Colours, fonts and icons shared by the whole app."""
import os
import sys

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
FONTS_DIR = os.path.join(ASSETS, "fonts")
ICONS_DIR = os.path.join(ASSETS, "icons")
SOUNDS_DIR = os.path.join(ASSETS, "sounds")
if getattr(sys, "frozen", False):   # packaged .exe: keep the downloaded model in the user's AppData
    MODELS_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "HandKeys", "models")
else:
    MODELS_DIR = os.path.join(ROOT, "models")

# ---- colours (taken from the schematic) ----
BLUE = QColor("#5271FF")        # app background, hand skeleton, active things
BLUE_LIGHT = QColor("#38B6FF")  # secondary corner handles
CARD = QColor("#8FA2FF")        # element cards in the editor
INK = QColor("#111111")         # dark icons / big letter
GREY = QColor("#D2D2D2")        # progress track, divider
WHITE = QColor("#FFFFFF")


def white(alpha: float) -> QColor:
    c = QColor(255, 255, 255)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def with_alpha(color: QColor, alpha: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, alpha)) * color.alphaF())
    return c


def lerp(a, b, t):
    return a + (b - a) * t


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor.fromRgbF(
        lerp(a.redF(), b.redF(), t),
        lerp(a.greenF(), b.greenF(), t),
        lerp(a.blueF(), b.blueF(), t),
        lerp(a.alphaF(), b.alphaF(), t),
    )


# ---- fonts ----
FONT_UI = "Montserrat"
FONT_MONO = "Major Mono Display"


def load_fonts():
    """Register the bundled fonts and remember their real family names."""
    global FONT_UI, FONT_MONO
    for fname, which in (("Montserrat-Medium.ttf", "ui"), ("MajorMonoDisplay-Regular.ttf", "mono")):
        path = os.path.join(FONTS_DIR, fname)
        fid = QFontDatabase.addApplicationFont(path)
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if fams:
            if which == "ui":
                FONT_UI = fams[0]
            else:
                FONT_MONO = fams[0]


def font(px: float, mono: bool = False, bold: bool = False) -> QFont:
    f = QFont(FONT_MONO if mono else FONT_UI)
    f.setPixelSize(max(1, int(round(px))))
    f.setWeight(QFont.Bold if bold else QFont.Medium)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


# ---- icons (Material Symbols Rounded, filled, weight 400 / optical size 24) ----
_svg_cache = {}
_pix_cache = {}


def _svg_bytes(name: str, color: QColor) -> QByteArray:
    if name not in _svg_cache:
        with open(os.path.join(ICONS_DIR, name + ".svg"), "r", encoding="utf-8") as fh:
            _svg_cache[name] = fh.read()
    svg = _svg_cache[name].replace("<path ", '<path fill="%s" ' % color.name(), 1)
    return QByteArray(svg.encode("utf-8"))


def icon_pixmap(name: str, size: float, color: QColor, dpr: float = 1.0) -> QPixmap:
    px = max(1, int(round(size * dpr)))
    key = (name, px, color.rgba())
    pm = _pix_cache.get(key)
    if pm is None:
        pm = QPixmap(px, px)
        pm.fill(Qt.transparent)
        r = QSvgRenderer(_svg_bytes(name, color))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r.render(p, QRectF(0, 0, px, px))
        p.end()
        pm.setDevicePixelRatio(dpr)
        if len(_pix_cache) > 600:
            _pix_cache.clear()
        _pix_cache[key] = pm
    return pm


def draw_icon(p: QPainter, name: str, center_x: float, center_y: float, size: float,
              color: QColor, opacity: float = 1.0, rotation: float = 0.0):
    if opacity <= 0.003:
        return
    dpr = p.device().devicePixelRatioF() if p.device() else 1.0
    pm = icon_pixmap(name, size, color, dpr)
    p.save()
    p.setOpacity(p.opacity() * opacity)
    p.translate(center_x, center_y)
    if rotation:
        p.rotate(rotation)
    p.drawPixmap(QRectF(-size / 2, -size / 2, size, size), pm, QRectF(0, 0, pm.width(), pm.height()))
    p.restore()
