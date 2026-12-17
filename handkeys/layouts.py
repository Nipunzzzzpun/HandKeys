"""Key layouts (keyboard, numpad, trackpad) and placed elements."""
import math
import uuid

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen, QPolygonF, QTransform

from . import theme


class Key:
    __slots__ = ("label", "spec", "x", "y", "w", "h", "shift_label")

    def __init__(self, label, spec, x, y, w=1.0, h=1.0, shift_label=None):
        self.label, self.spec = label, spec
        self.x, self.y, self.w, self.h = x, y, w, h
        self.shift_label = shift_label

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2


class Layout:
    def __init__(self, kind, title, w, h, keys, pad=0.3):
        self.kind, self.title = kind, title
        self.keys = keys
        self.pad = pad
        self.w = w + pad * 2   # total size in "key units"
        self.h = h + pad * 2
        for k in keys:
            k.x += pad
            k.y += pad

    def key_at(self, u, v):
        for i, k in enumerate(self.keys):
            if k.x <= u <= k.x + k.w and k.y <= v <= k.y + k.h:
                return i
        return None

    def nearest(self, u, v, n=4):
        d = []
        for i, k in enumerate(self.keys):
            dx = max(abs(u - k.cx) - k.w / 2, 0)
            dy = max(abs(v - k.cy) - k.h / 2, 0)
            d.append((math.hypot(dx, dy) + 0.01 * math.hypot(u - k.cx, v - k.cy), i))
        d.sort()
        return [i for _, i in d[:n]]


def _row(y, items, x=0.0):
    keys = []
    for it in items:
        label, spec, w = it[0], it[1], (it[2] if len(it) > 2 else 1.0)
        shift = it[3] if len(it) > 3 else None
        keys.append(Key(label, spec, x, y, w, 1.0, shift))
        x += w
    return keys


def _letters(s):
    return [(c.upper(), c) for c in s]


def build_keyboard():
    keys = []
    keys += _row(0, [("esc", "esc")] + _letters("qwertyuiop") + [("⌫", "backspace")])
    keys += _row(1, [("caps\nlock", "caps")] + _letters("asdfghjkl") + [("⏎", "enter", 2.0)])
    keys += _row(2, [("shift", "shift", 2.0)] + _letters("zxcvbnm") +
                 [(",", ",", 1.0, "<"), ("↑", "up"), (".", ".", 1.0, ">")])
    keys += _row(3, [("Ctrl", "ctrl"), ("win", "win"), ("Alt", "alt"), ("", "space", 5.0),
                     ("☰", "menu"), ("←", "left"), ("↓", "down"), ("→", "right")])
    return Layout("keyboard", "Keyboard", 12, 4, keys)


def build_numpad():
    keys = []
    keys += _row(0, [("num", "numlock"), ("/", "/"), ("*", "*"), ("-", "-")])
    keys += _row(1, [("7", "7"), ("8", "8"), ("9", "9")])
    keys += _row(2, [("4", "4"), ("5", "5"), ("6", "6")])
    keys += _row(3, [("1", "1"), ("2", "2"), ("3", "3")])
    keys += _row(4, [("0", "0", 2.0), (".", ".")])
    keys.append(Key("+", "+", 3, 1, 1, 2))
    keys.append(Key("⏎", "enter", 3, 3, 1, 2))
    return Layout("numpad", "Numpad", 4, 5, keys)


PAD_H = 3.5   # trackpad: the surface is above this line, the Left / Right buttons below it


def build_trackpad():
    keys = [Key("Left", "mouse_left", 0, PAD_H, 3.5, 4.6 - PAD_H),
            Key("Right", "mouse_right", 3.5, PAD_H, 3.5, 4.6 - PAD_H)]
    return Layout("trackpad", "Trackpad", 7, 4.6, keys, pad=0.0)


LAYOUTS = {"keyboard": build_keyboard(), "numpad": build_numpad(), "trackpad": build_trackpad()}
DEFAULT_WIDTH = {"keyboard": 0.62, "numpad": 0.22, "trackpad": 0.30}   # fraction of camera width


def _quad_poly(quad, sx=1.0, sy=1.0):
    return QPolygonF([QPointF(x * sx, y * sy) for x, y in quad])


class Element:
    """A layout placed on the camera image. quad = 4 normalized points (TL, TR, BR, BL of the layout)."""

    def __init__(self, kind, quad, eid=None):
        self.kind = kind
        self.quad = [tuple(p) for p in quad]   # position when the surface anchor was set
        self.id = eid or uuid.uuid4().hex[:8]
        self.invert_x = False                   # trackpad: swap left / right movement
        self.invert_y = False                   # trackpad: swap up / down movement
        self.warp = None                        # QTransform: anchor frame -> current frame (surface tracking)

    def view_quad(self):
        """Where the element is in the current camera image (follows the surface)."""
        if self.warp is None:
            return list(self.quad)
        return [(pt.x(), pt.y()) for pt in (self.warp.map(QPointF(x, y)) for x, y in self.quad)]

    def set_view_quad(self, q):
        """Set the element's position in current-image coordinates."""
        if self.warp is not None:
            inv, ok = self.warp.inverted()
            if ok:
                self.quad = [(pt.x(), pt.y()) for pt in (inv.map(QPointF(x, y)) for x, y in q)]
                return
        self.quad = [tuple(p) for p in q]

    def bake(self):
        """Freeze the current tracked position as the new anchor position."""
        self.quad = self.view_quad()
        self.warp = None

    @property
    def layout(self):
        return LAYOUTS[self.kind]

    def transform(self, W=1.0, H=1.0):
        lay = self.layout
        src = QPolygonF([QPointF(0, 0), QPointF(lay.w, 0), QPointF(lay.w, lay.h), QPointF(0, lay.h)])
        t = QTransform.quadToQuad(src, _quad_poly(self.view_quad(), W, H))
        return t if t is not None else QTransform()

    def locate(self, nx, ny):
        """Normalized image point -> layout units (u, v) or None if outside the element."""
        t, ok = self.transform().inverted()
        if not ok:
            return None
        p = t.map(QPointF(nx, ny))
        u, v = p.x(), p.y()
        lay = self.layout
        margin = 0.15
        if -margin <= u <= lay.w + margin and -margin <= v <= lay.h + margin:
            return u, v
        return None

    def bbox(self, W, H):
        q = self.view_quad()
        xs = [x * W for x, _ in q]
        ys = [y * H for _, y in q]
        return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def centroid(self):
        q = self.view_quad()
        return (sum(x for x, _ in q) / 4, sum(y for _, y in q) / 4)

    def rotate(self, steps=1):
        steps %= 4
        self.quad = self.quad[-steps:] + self.quad[:-steps] if steps else self.quad

    def to_dict(self):
        d = {"kind": self.kind, "quad": self.view_quad(), "id": self.id}
        if self.invert_x:
            d["invert_x"] = True
        if self.invert_y:
            d["invert_y"] = True
        return d

    @staticmethod
    def from_dict(d):
        el = Element(d["kind"], d["quad"], d.get("id"))
        el.invert_x = bool(d.get("invert_x", False))
        el.invert_y = bool(d.get("invert_y", False))
        return el

    @staticmethod
    def from_rect(kind, x, y, w, h, flipped):
        q = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        if flipped:
            q = q[2:] + q[:2]   # layout TL lands on the rect's bottom-right: upside down
        return Element(kind, q)


def default_rect(kind, aspect):
    """Default normalized rect (x, y, w, h) for an element, given camera aspect (w/h)."""
    lay = LAYOUTS[kind]
    w = DEFAULT_WIDTH[kind]
    h = w * aspect * lay.h / lay.w
    return (0.5 - w / 2, 0.62 - h / 2, w, h)


# ---------------------------------------------------------------- drawing
def paint_layout(p: QPainter, lay: Layout, opacity=1.0, px_per_unit=100.0, highlight=None,
                 flash=None, latched=(), outline=theme.BLUE, mini=False, accent=None, only=None):
    """Paint a layout in layout units (p must already be transformed so 1 unit = 1 key).

    highlight: {key_index: 0..1 amount}, flash: {key_index: 0..1}, latched: specs shown as active.
    px_per_unit: on-screen size of one unit, used to keep line widths sensible.
    """
    highlight = highlight or {}
    flash = flash or {}
    accent = accent or outline
    p.save()
    p.setOpacity(p.opacity() * opacity)
    p.setRenderHint(QPainter.Antialiasing)
    u = 1.0 / max(px_per_unit, 1e-3)  # one screen pixel in layout units
    frame = QRectF(0, 0, lay.w, lay.h)

    if lay.kind == "trackpad":
        if only is None:
            p.setPen(QPen(outline, 3 * u))
            p.setBrush(theme.white(0.35))
            p.drawRoundedRect(frame.adjusted(1.5 * u, 1.5 * u, -1.5 * u, -1.5 * u), 0.45, 0.45)
            # line between the surface and the buttons, and between the two buttons
            p.setPen(QPen(theme.with_alpha(outline, 0.6), 1.6 * u))
            p.drawLine(QPointF(0.25, PAD_H), QPointF(lay.w - 0.25, PAD_H))
            p.drawLine(QPointF(lay.w / 2, PAD_H + 0.18), QPointF(lay.w / 2, lay.h - 0.18))
            if not mini:
                p.save()
                p.translate(lay.w / 2, PAD_H / 2)
                p.scale(u, u)
                p.setPen(theme.with_alpha(outline, 0.55))
                p.setFont(theme.font(max(10, 0.42 * px_per_unit)))
                p.drawText(QRectF(-500, -100, 1000, 200), Qt.AlignCenter, "Trackpad")
                p.restore()
        for i, k in enumerate(lay.keys):            # Left / Right click buttons
            if only is not None and i not in only:
                continue
            amt = max(flash.get(i, 0.0), highlight.get(i, 0.0) * 0.28)
            r = QRectF(k.x + 0.14, k.y + 0.12, k.w - 0.28, k.h - 0.24)
            if amt > 0.01:
                p.setPen(Qt.NoPen)
                p.setBrush(theme.with_alpha(accent, amt))
                p.drawRoundedRect(r, 0.22, 0.22)
            p.save()
            p.translate(r.center())
            p.scale(u, u)
            p.setPen(theme.lerp_color(theme.with_alpha(outline, 0.75), theme.WHITE, min(1.0, amt * 1.2)))
            p.setFont(theme.font(max(8, 0.30 * px_per_unit)))
            rw, rh = r.width() * px_per_unit, r.height() * px_per_unit
            p.drawText(QRectF(-rw / 2, -rh / 2, rw, rh), Qt.AlignCenter, k.label)
            p.restore()
        p.restore()
        return

    # outer frame
    if only is None:
        p.setPen(QPen(outline, (3 if not mini else 1.2) * u))
        p.setBrush(theme.white(0.30))
        p.drawRoundedRect(frame.adjusted(1.5 * u, 1.5 * u, -1.5 * u, -1.5 * u), 0.35, 0.35)

    inset = 0.07
    fpx = 0.34 * px_per_unit
    small_fpx = 0.22 * px_per_unit
    key_pen = QPen(outline, (1.6 if not mini else 0.9) * u)
    for i, k in enumerate(lay.keys):
        if only is not None and i not in only:
            continue
        r = QRectF(k.x + inset, k.y + inset, k.w - inset * 2, k.h - inset * 2)
        hl = highlight.get(i, 0.0)
        fl = flash.get(i, 0.0)
        on = 1.0 if k.spec in latched else 0.0
        fill_amt = max(fl, on * 0.85)
        fill = theme.lerp_color(theme.white(0.92), accent, max(fill_amt, hl * 0.28))
        p.setPen(key_pen)
        p.setBrush(fill)
        p.drawRoundedRect(r, 0.16, 0.16)
        if k.spec == "space":
            p.setPen(QPen(theme.lerp_color(outline, theme.WHITE, fill_amt), 1.6 * u))
            p.drawLine(QPointF(r.center().x() - r.width() * 0.3, r.bottom() - r.height() * 0.28),
                       QPointF(r.center().x() + r.width() * 0.3, r.bottom() - r.height() * 0.28))
            continue
        if mini and px_per_unit < 9:
            continue
        txt = k.label
        multi = "\n" in txt or len(txt) > 2
        size = small_fpx if multi else fpx
        p.save()
        p.translate(r.center())
        p.scale(u, u)  # draw text in screen pixels
        p.setPen(theme.lerp_color(outline, theme.WHITE, fill_amt))
        p.setFont(theme.font(max(4, size)))
        rw, rh = r.width() * px_per_unit, r.height() * px_per_unit
        p.drawText(QRectF(-rw / 2, -rh / 2, rw, rh), Qt.AlignCenter, txt)
        p.restore()
    p.restore()
