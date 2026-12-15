"""Dramatic startup animation. Everything is drawn from the time since it started."""
import math
import time

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from . import __version__, theme

CARD_W, CARD_H = 900.0, 450.0    # design size of the card (matches the mockup)
MARGIN = 140.0                   # transparent room around the card for the shockwave
INTRO_END = 2.55                 # seconds until the intro is fully on screen
EXIT_LEN = 0.65

# stripes: (x at the top edge, width), alternating shades, leaning down-right like the mockup
STRIPES = [(445, 125, 0.13), (570, 68, 0.24), (638, 62, 0.13), (700, 70, 0.24), (770, 60, 0.13),
           (830, 72, 0.24), (902, 80, 0.13)]
LEAN = 0.80                      # how far right a stripe moves per unit down

_curves = {}


def ease(kind, t):
    t = max(0.0, min(1.0, t))
    c = _curves.get(kind)
    if c is None:
        c = _curves[kind] = QEasingCurve(kind)
    return c.valueForProgress(t)


def seg(t, start, length):
    """0..1 progress of a segment of the timeline."""
    return max(0.0, min(1.0, (t - start) / length))


class Splash(QWidget):
    intro_done = Signal()
    finished = Signal()

    def __init__(self, speed=1.0):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.PointingHandCursor)
        self.speed = max(0.25, speed) * 0.7   # 0.7 = a bit slower and more dramatic
        scr = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.k = min(1.0, scr.width() * 0.42 / CARD_W)
        w = int((CARD_W + MARGIN * 2) * self.k)
        h = int((CARD_H + MARGIN * 2) * self.k)
        self.setGeometry(scr.x() + (scr.width() - w) // 2, scr.y() + (scr.height() - h) // 2, w, h)

        self.t0 = time.perf_counter()
        self.skip = 0.0
        self.exit_at = None
        self.loading = True
        self._intro_sent = False
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(7)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

        self.title_font = theme.font(96 * self.k)
        self.sub_font = theme.font(19 * self.k)
        fm = QFontMetricsF(self.title_font)
        self.title = "HandKeys"
        self.letter_x = [fm.horizontalAdvance(self.title[:i]) for i in range(len(self.title))]
        self.lines = ["Made possible using Python, this is the build", "version %s" % __version__]

    # ------------------------------------------------------------ timeline control
    def now(self):
        return (time.perf_counter() - self.t0) * self.speed + self.skip

    def mouseReleaseEvent(self, e):
        t = self.now()
        if t < INTRO_END:
            self.skip += INTRO_END - t   # jump to the end of the intro

    def finish(self):
        """Start the exit as soon as the intro has finished playing."""
        self.loading = False
        self.exit_at = max(self.now(), INTRO_END + 0.25)

    def _tick(self):
        t = self.now()
        if not self._intro_sent and t >= INTRO_END:
            self._intro_sent = True
            self.intro_done.emit()
        if self.exit_at is not None and t >= self.exit_at + EXIT_LEN:
            self.timer.stop()
            self.finished.emit()
            self.close()
            return
        self.update()

    # ------------------------------------------------------------ drawing
    def paintEvent(self, e):
        t = self.now()
        k = self.k
        out = seg(t, self.exit_at, EXIT_LEN) if self.exit_at is not None else 0.0
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        card = QRectF(MARGIN * k, MARGIN * k, CARD_W * k, CARD_H * k)
        c = card.center()

        # 1) a dot pops in, then swells into the card
        pop = ease(QEasingCurve.OutBack, seg(t, 0.0, 0.28))
        grow = ease(QEasingCurve.OutQuint, seg(t, 0.28, 0.62))
        dot = 70 * k * pop
        w = theme.lerp(dot, card.width(), grow)
        h = theme.lerp(dot, card.height(), grow)
        rad = theme.lerp(dot / 2, 48 * k, grow)
        # exit: the whole card (text included) bursts outward while fading
        sc = 1.0 + 0.10 * ease(QEasingCurve.InCubic, out)
        op = 1.0 - ease(QEasingCurve.InQuad, out)
        shape = QRectF(c.x() - w / 2, c.y() - h / 2, w, h)
        if w < 1:
            return
        p.translate(c)
        p.scale(sc, sc)
        p.translate(-c)
        p.setOpacity(op)

        # shockwave ring when the card lands
        ring = seg(t, 0.78, 0.75)
        if 0 < ring < 1:
            rr = ease(QEasingCurve.OutCubic, ring)
            p.save()
            p.setOpacity(op * (1 - rr) * 0.9)
            p.setPen(QPen(theme.BLUE, (10 - 8 * rr) * k))
            p.setBrush(Qt.NoBrush)
            grow_px = 110 * k * rr
            p.drawRoundedRect(card.adjusted(-grow_px, -grow_px, grow_px, grow_px), 48 * k + grow_px, 48 * k + grow_px)
            p.restore()

        path = QPainterPath()
        path.addRoundedRect(shape, rad, rad)
        p.fillPath(path, theme.BLUE)
        p.save()
        p.setClipPath(path)

        # 2) stripes sweep in along their own direction, one after another
        for i, (x0, sw, a) in enumerate(STRIPES):
            s_in = ease(QEasingCurve.OutCubic, seg(t, 0.62 + i * 0.075, 0.75))
            s_out = ease(QEasingCurve.InCubic, seg(t, (self.exit_at or 1e9) + i * 0.03, EXIT_LEN * 0.7))
            if s_in <= 0:
                continue
            travel = 520 * k * (1 - s_in) - 620 * k * s_out
            dx, dy = travel * LEAN, -travel
            x = card.x() + x0 * k
            poly = [QPointF(x + dx, card.top() + dy),
                    QPointF(x + sw * k + dx, card.top() + dy),
                    QPointF(x + sw * k + CARD_H * k * LEAN + dx, card.bottom() + dy),
                    QPointF(x + CARD_H * k * LEAN + dx, card.bottom() + dy)]
            sp = QPainterPath()
            sp.moveTo(poly[0])
            for q in poly[1:]:
                sp.lineTo(q)
            sp.closeSubpath()
            p.fillPath(sp, theme.white(a * s_in))

        # 4) glint sweeping across the card
        g = seg(t, 1.78, 0.6)
        if 0 < g < 1:
            gx = card.left() - 300 * k + (card.width() + 600 * k) * ease(QEasingCurve.InOutSine, g)
            grad = QLinearGradient(gx - 120 * k, card.top(), gx + 120 * k, card.bottom())
            grad.setColorAt(0.0, theme.white(0))
            grad.setColorAt(0.5, theme.white(0.22))
            grad.setColorAt(1.0, theme.white(0))
            p.fillRect(card, grad)
        p.restore()

        # 3) title letters drop in one by one
        p.setFont(self.title_font)
        fm = QFontMetricsF(self.title_font)
        base_x = card.x() + 82 * k
        base_y = card.y() + 265 * k
        for i, ch in enumerate(self.title):
            lt = ease(QEasingCurve.OutBack, seg(t, 0.92 + i * 0.06, 0.55))
            lo = seg(t, 0.92 + i * 0.06, 0.25)
            lx = ease(QEasingCurve.InBack, seg(t, (self.exit_at or 1e9) + i * 0.025, EXIT_LEN * 0.8))
            if lo <= 0:
                continue
            p.save()
            p.setOpacity(op * lo * (1 - lx))
            x = base_x + self.letter_x[i]
            y = base_y + (1 - lt) * 70 * k - lx * 90 * k
            cw = fm.horizontalAdvance(ch)
            p.translate(x + cw / 2, y)
            s = 1.0 + 0.35 * (1 - lt)
            p.scale(s, s)
            p.rotate(-8 * (1 - lt))
            p.setPen(theme.WHITE)
            p.drawText(QPointF(-cw / 2, 0), ch)
            p.restore()

        # 5) subtitle types itself out
        p.setFont(self.sub_font)
        total = sum(len(s) for s in self.lines)
        typed = int(total * seg(t, 1.55, 0.75))
        sub_op = seg(t, 1.5, 0.2) * (1 - ease(QEasingCurve.InQuad, out * 1.4))
        p.setOpacity(op * sub_op)
        p.setPen(theme.WHITE)
        y = card.y() + 383 * k
        shown = typed
        caret_line = None
        for li, line in enumerate(self.lines):
            part = line[:max(0, shown)]
            p.drawText(QPointF(base_x, y + li * 27 * k), part)
            if 0 < shown <= len(line) or (shown > len(line) and li == len(self.lines) - 1):
                caret_line = (li, QFontMetricsF(self.sub_font).horizontalAdvance(part))
            shown -= len(line)
        if caret_line and (typed < total or int(t * 2.5) % 2 == 0) and t < INTRO_END + 0.8:
            li, cx = caret_line
            p.fillRect(QRectF(base_x + cx + 3 * k, y + li * 27 * k - 17 * k, 2 * k, 21 * k), theme.WHITE)

        # still loading after the intro? three soft dots bottom-right
        if self.loading and t > INTRO_END:
            p.setOpacity(op * min(1.0, (t - INTRO_END) * 3))
            for i in range(3):
                ph = (math.sin((t * 5) - i * 0.9) + 1) / 2
                p.setBrush(theme.white(0.35 + 0.65 * ph))
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(card.right() - (70 - i * 18) * k, card.bottom() - 46 * k), 4.5 * k, 4.5 * k)
        p.end()
