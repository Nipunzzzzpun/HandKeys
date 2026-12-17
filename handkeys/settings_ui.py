"""Settings page: custom animated controls laid out from a simple spec."""
import os

from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRectF, Qt,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QIntValidator, QPainter, QPen
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QLineEdit, QMenu, QWidget

from . import theme
from .config import DEFAULTS

MENU_CSS = """
QMenu {{ background: white; border: none; border-radius: {r}px; padding: {p}px; }}
QMenu::item {{ color: #111111; padding: {ip}px {ih}px; border-radius: {ir}px; font-family: '{f}'; font-size: {fs}px; }}
QMenu::item:selected {{ background: #5271FF; color: white; }}
"""


def styled_menu(parent, s):
    m = QMenu(parent)
    m.setWindowFlags(m.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    m.setAttribute(Qt.WA_TranslucentBackground)
    m.setStyleSheet(MENU_CSS.format(r=int(18 * s), p=int(8 * s), ip=int(9 * s), ih=int(18 * s),
                                    ir=int(12 * s), f=theme.FONT_UI, fs=max(11, int(17 * s))))
    return m


class _Anim:
    """Tiny helper: animate a float attribute and repaint the widget."""

    def __init__(self, widget, value=0.0, ms=220):
        self.w, self.v, self.ms = widget, value, ms
        self.a = QVariantAnimation(widget)
        self.a.setEasingCurve(QEasingCurve.OutCubic)
        self.a.valueChanged.connect(self._set)

    def _set(self, v):
        self.v = float(v)
        self.w.update()

    def to(self, target, ms=None):
        self.a.stop()
        self.a.setDuration(int((ms or self.ms) * getattr(self.w, "anim_mult", 1.0)))
        self.a.setStartValue(self.v)
        self.a.setEndValue(float(target))
        self.a.start()


class Toggle(QWidget):
    toggled = Signal(bool)

    def __init__(self, s, checked, parent=None):
        super().__init__(parent)
        self.s = s
        self.checked = checked
        self.setFixedSize(int(130 * s), int(46 * s))
        self.setCursor(Qt.PointingHandCursor)
        self.knob = _Anim(self, 1.0 if checked else 0.0, 260)
        self.hov = _Anim(self, 0.0, 150)

    def set_checked(self, c, emit=True):
        if c == self.checked:
            return
        self.checked = c
        self.knob.to(1.0 if c else 0.0)
        if emit:
            self.toggled.emit(c)

    def set_value(self, v):
        self.set_checked(bool(v), emit=False)

    def mouseReleaseEvent(self, e):
        if self.rect().contains(e.position().toPoint()):
            self.set_checked(not self.checked)

    def enterEvent(self, e):
        self.hov.to(1)

    def leaveEvent(self, e):
        self.hov.to(0)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        w, h = self.width(), self.height()
        t = self.knob.v
        p.setPen(Qt.NoPen)
        p.setBrush(theme.lerp_color(theme.white(0.14 + 0.06 * self.hov.v), theme.BLUE, t))
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        m = 3 * self.s
        d = h - 2 * m
        kw = d * (1.45 + 0.12 * self.hov.v)
        x = m + (w - 2 * m - kw) * t
        p.setBrush(theme.WHITE)
        p.drawRoundedRect(QRectF(x, m, kw, d), d / 2, d / 2)


class Slider(QWidget):
    valueChanged = Signal(float)

    def __init__(self, s, lo, hi, value, fmt, step=0.0, width=300, parent=None):
        super().__init__(parent)
        self.s, self.lo, self.hi, self.step, self.fmt = s, lo, hi, step, fmt
        self.value = value
        self.setFixedSize(int(width * s), int(50 * s))
        self.setCursor(Qt.PointingHandCursor)
        self.grab = _Anim(self, 0.0, 150)

    def set_value(self, v):
        self.value = v
        self.update()

    def _from_x(self, x):
        m = 10 * self.s
        t = max(0.0, min(1.0, (x - m) / (self.width() - 2 * m)))
        v = self.lo + (self.hi - self.lo) * t
        if self.step:
            v = round(v / self.step) * self.step
        return v

    def mousePressEvent(self, e):
        self.grab.to(1)
        self._update(e.position().x())

    def mouseMoveEvent(self, e):
        self._update(e.position().x())

    def mouseReleaseEvent(self, e):
        self.grab.to(0)

    def _update(self, x):
        v = self._from_x(x)
        if v != self.value:
            self.value = v
            self.valueChanged.emit(v)
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.s
        m = 10 * s
        y = 18 * s
        w = self.width() - 2 * m
        t = (self.value - self.lo) / ((self.hi - self.lo) or 1)
        p.setPen(QPen(theme.white(0.45), 3 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(m, y), QPointF(m + w, y))
        p.setPen(QPen(theme.WHITE, 3 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(m, y), QPointF(m + w * t, y))
        r = (9 + 3 * self.grab.v) * s
        p.setPen(Qt.NoPen)
        p.setBrush(theme.WHITE)
        p.drawEllipse(QPointF(m + w * t, y), r, r)
        p.setPen(theme.WHITE)
        p.setFont(theme.font(12 * s))
        p.drawText(QRectF(0, y + 12 * s, self.width(), 18 * s), Qt.AlignRight | Qt.AlignVCenter, self.fmt(self.value))


class Dropdown(QWidget):
    changed = Signal(object)

    def __init__(self, s, options, value, width=528, parent=None):
        super().__init__(parent)
        self.s, self.options, self.value = s, options, value
        self.setFixedSize(int(width * s), int(52 * s))
        self.setCursor(Qt.PointingHandCursor)
        self.hov = _Anim(self, 0.0, 150)
        self.spin = _Anim(self, 0.0, 200)

    def set_value(self, v):
        self.value = v
        self.update()

    def label(self):
        for v, lab in self.options:
            if v == self.value:
                return lab
        if isinstance(self.value, int):
            return "Camera %d (not connected)" % (self.value + 1)
        return str(self.value)

    def enterEvent(self, e):
        self.hov.to(1)

    def leaveEvent(self, e):
        self.hov.to(0)

    def mouseReleaseEvent(self, e):
        m = styled_menu(self, self.s)
        m.setMinimumWidth(self.width())
        for v, lab in self.options:
            act = m.addAction(lab)
            act.setData(v)
        self.spin.to(1)
        act = m.exec(self.mapToGlobal(QPoint(0, self.height() + int(6 * self.s))))
        self.spin.to(0)
        if act is not None and act.data() != self.value:
            self.value = act.data()
            self.changed.emit(self.value)
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s, w, h = self.s, self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(theme.lerp_color(theme.WHITE, QColor("#EEF1FF"), self.hov.v))
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        p.setPen(theme.INK)
        p.setFont(theme.font(21 * s))
        p.drawText(QRectF(28 * s, 0, w - 90 * s, h), Qt.AlignVCenter | Qt.AlignLeft, self.label())
        theme.draw_icon(p, "arrow_drop_down", w - 40 * s, h / 2, 34 * s, theme.INK, rotation=180 * self.spin.v)


class XYField(QWidget):
    changed = Signal(int, int)

    def __init__(self, s, x, y, width=528, parent=None):
        super().__init__(parent)
        self.s = s
        self.setFixedSize(int(width * s), int(52 * s))
        css = ("QLineEdit{background:transparent;border:none;color:#111111;font-family:'%s';font-size:%dpx;"
               "selection-background-color:#5271FF;}" % (theme.FONT_MONO, max(10, int(29 * s))))
        self.edits = []
        half = self.width() / 2
        for i, val in enumerate((x, y)):
            ed = QLineEdit(str(int(val)), self)
            ed.setValidator(QIntValidator(-20000, 20000, ed))
            ed.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            ed.setStyleSheet(css)
            ed.setGeometry(int(i * half + 30 * s), 0, int(half - 50 * s), self.height())
            ed.editingFinished.connect(self._emit)
            self.edits.append(ed)

    def set_values(self, x, y):
        self.edits[0].setText(str(int(x)))
        self.edits[1].setText(str(int(y)))

    def _emit(self):
        try:
            self.changed.emit(int(self.edits[0].text() or 0), int(self.edits[1].text() or 0))
        except ValueError:
            pass

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s, w, h = self.s, self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(theme.WHITE)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        p.setPen(QPen(theme.GREY, 2 * s))
        p.drawLine(QPointF(w / 2, h * 0.2), QPointF(w / 2, h * 0.8))
        p.setPen(theme.BLUE)
        p.setFont(theme.font(13 * s))
        p.drawText(QPointF(18 * s, 20 * s), "x")
        p.drawText(QPointF(w / 2 + 18 * s, 20 * s), "y")


class TextField(QWidget):
    """White pill with a text box (used for the camera URL)."""
    changed = Signal(str)

    def __init__(self, s, text, placeholder, width=528, parent=None):
        super().__init__(parent)
        self.s = s
        self.setFixedSize(int(width * s), int(52 * s))
        self.edit = QLineEdit(str(text), self)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setStyleSheet(
            "QLineEdit{background:transparent;border:none;color:#111111;font-family:'%s';font-size:%dpx;"
            "selection-background-color:#5271FF;} QLineEdit:disabled{color:#8A8FA8;}"
            % (theme.FONT_UI, max(9, int(17 * s))))
        self.edit.setGeometry(int(26 * s), 0, int(self.width() - 52 * s), self.height())
        self.edit.editingFinished.connect(lambda: self.changed.emit(self.edit.text().strip()))

    def set_value(self, v):
        if self.edit.text() != str(v):
            self.edit.setText(str(v))

    def changeEvent(self, e):
        self.update()
        super().changeEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(theme.WHITE if self.isEnabled() else theme.white(0.45))
        p.drawRoundedRect(QRectF(0, 0, self.width(), h), h / 2, h / 2)


class PillButton(QWidget):
    clicked = Signal()

    def __init__(self, s, text, width=220, parent=None):
        super().__init__(parent)
        self.s, self.text = s, text
        self.setFixedSize(int(width * s), int(46 * s))
        self.setCursor(Qt.PointingHandCursor)
        self.hov = _Anim(self, 0.0, 150)

    def enterEvent(self, e):
        self.hov.to(1)

    def leaveEvent(self, e):
        self.hov.to(0)

    def mouseReleaseEvent(self, e):
        if self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(theme.lerp_color(theme.WHITE, QColor("#EEF1FF"), self.hov.v))
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        p.setPen(theme.BLUE)
        p.setFont(theme.font(18 * self.s))
        p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, self.text)


class IconButton(QWidget):
    clicked = Signal()

    def __init__(self, s, icon, size=40, color=theme.WHITE, parent=None):
        super().__init__(parent)
        self.s, self.icon, self.color = s, icon, color
        self.setFixedSize(int(size * s), int(size * s))
        self.setCursor(Qt.PointingHandCursor)
        self.rot = _Anim(self, 0.0, 600)
        self.hov = _Anim(self, 0.0, 150)

    def enterEvent(self, e):
        self.hov.to(1)

    def leaveEvent(self, e):
        self.hov.to(0)

    def mouseReleaseEvent(self, e):
        self.rot.v = 0.0
        self.rot.to(-360)
        self.clicked.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        theme.draw_icon(p, self.icon, w / 2, w / 2, w * (0.8 + 0.08 * self.hov.v), self.color, rotation=self.rot.v)


class ResetIcon(QWidget):
    """'Reset to default' button that fades in only when its setting differs from the default."""
    clicked = Signal()

    def __init__(self, s, parent=None):
        super().__init__(parent)
        self.s = s
        self.setFixedSize(int(36 * s), int(36 * s))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Reset to default")
        self.vis = _Anim(self, 0.0, 240)
        self.hov = _Anim(self, 0.0, 150)
        self.rot = _Anim(self, 0.0, 450)
        self.shown = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_shown(self, on, instant=False):
        if on == self.shown:
            return
        self.shown = on
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not on)
        if instant:
            self.vis.v = 1.0 if on else 0.0
            self.update()
        else:
            self.vis.to(1.0 if on else 0.0)

    def enterEvent(self, e):
        self.hov.to(1)

    def leaveEvent(self, e):
        self.hov.to(0)

    def mouseReleaseEvent(self, e):
        if self.shown and self.rect().contains(e.position().toPoint()):
            self.rot.v = 0.0
            self.rot.to(-360)
            self.clicked.emit()

    def paintEvent(self, e):
        if self.vis.v <= 0.01:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        size = w * (0.55 + 0.30 * self.vis.v + 0.08 * self.hov.v)
        theme.draw_icon(p, "reset_wrench", w / 2, w / 2, size, theme.WHITE, opacity=self.vis.v,
                        rotation=self.rot.v)


class Pager(QWidget):
    changed = Signal(int)

    def __init__(self, s, count, index, parent=None):
        super().__init__(parent)
        self.s, self.count, self.index = s, count, index
        self.setFixedSize(int((22 + 20 * count + 78) * s), int(42 * s))
        self.dot = _Anim(self, float(index), 320)

    def mousePressEvent(self, e):
        e.accept()                       # clicking the dots/arrows never starts a page swipe
        self._press_x = e.position().x()

    def set_index(self, i):
        i = max(0, min(self.count - 1, i))
        if i != self.index:
            self.index = i
            self.dot.to(i)
            self.changed.emit(i)

    def mouseReleaseEvent(self, e):
        x = e.position().x()
        s = self.s
        if abs(x - getattr(self, "_press_x", x)) > 8 * s or not self.rect().contains(e.position().toPoint()):
            return                       # that was a drag, not a click
        dots_end = 22 * s + 20 * s * self.count
        if x < dots_end:
            self.set_index(int((x - 12 * s) // (20 * s)))
        elif x < dots_end + 40 * s:
            self.set_index(self.index - 1)
        else:
            self.set_index(self.index + 1)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s, w, h = self.s, self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(theme.WHITE)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        for i in range(self.count):
            k = max(0.0, 1.0 - abs(self.dot.v - i))
            p.setBrush(theme.lerp_color(QColor("#B9C6FF"), theme.BLUE, k))
            r = (5 + 1.2 * k) * s
            p.drawEllipse(QPointF(22 * s + 20 * s * i, h / 2), r, r)
        x0 = 22 * s + 20 * s * self.count
        theme.draw_icon(p, "chevron_left", x0 + 20 * s, h / 2, 30 * s, theme.INK,
                        opacity=1.0 if self.index > 0 else 0.3)
        theme.draw_icon(p, "chevron_right", x0 + 52 * s, h / 2, 30 * s, theme.INK,
                        opacity=1.0 if self.index < self.count - 1 else 0.3)


# ---------------------------------------------------------------- page spec
def _pct(v):
    return "%d%%" % round(v * 100)


def _ms(v):
    return "%d ms" % round(v)


def _sound_files():
    from .system import list_sounds
    files = [(f, f) for f in list_sounds()] or [("PlaceholderClick.wav", "PlaceholderClick.wav")]
    return files + [("__add__", "+  Add sound file…")]


def _camera_options():
    from .vision import list_cameras
    opts = [(i, name) for i, name in list_cameras()]
    return opts + [("url", "Phone / network camera (URL)"), ("rescan", "↻  Rescan cameras")]


PAGES = [
    ("General", [
        ("toggle", "mirror", "Correctly Mirror Camera"),
        ("toggle", "startup_pos", "Use startup position"),
        ("xy", "startup_x", "startup_y"),
        ("toggle", "sound", "Play sound on key press"),
        ("dropdown", "sound_file", _sound_files),
        ("slider", "volume", "Sound Volume", 0.0, 1.0, _pct, 0.01),
    ]),
    ("Camera", [
        ("dropdown", "camera_index", _camera_options),
        ("text", "camera_url", "Stream URL, e.g. http://192.168.1.20:8080/video"),
        ("dropdown", "resolution", lambda: [("640x480", "640 × 480"), ("1280x720", "1280 × 720 (HD)"),
                                            ("1920x1080", "1920 × 1080 (Full HD)")]),
        ("toggle", "skeleton", "Draw hand skeleton"),
        ("toggle", "two_hands", "Track both hands"),
        ("toggle", "anchor", "Anchor elements to the surface"),
    ]),
    ("Typing", [
        ("dropdown", "press_mode", lambda: [("tap", "Press: tap a finger down"),
                                            ("hover", "Press: hold a fingertip on a key"),
                                            ("pinch", "Press: point, then pinch")]),
        ("dropdown", "tap_axis", lambda: [("vertical", "Camera is in front of my hands"),
                                          ("depth", "Camera is above my hands")]),
        ("slider", "tap_sens", "Tap sensitivity", 0.0, 1.0, _pct, 0.05),
        ("slider", "hover_ms", "Hold time", 200, 1500, _ms, 50),
        ("slider", "repeat_ms", "Key repeat delay", 300, 2000, _ms, 50),
        ("slider", "trackpad_speed", "Trackpad speed", 0.3, 3.0, lambda v: "%.1fx" % v, 0.1),
    ]),
    ("Touch", [
        ("toggle", "better_tracking", "Better Tracking"),
        ("toggle", "touch_only", "Use only Better Tracking"),
        ("note", "Detects when a fingertip actually touches the desk, so keys go down on touch and up "
                 "when you lift (hold keys, press combos like Shift+A). Calibrate once so it learns your hands."),
        ("button", "calibrate", "Calibrate touch"),
        ("slider", "touch_sens", "Touch sensitivity", 0.0, 1.0, _pct, 0.05),
        ("slider", "trackpad_smoothing", "Trackpad smoothing", 0.0, 1.0, _pct, 0.05),
    ]),
    ("Window", [
        ("toggle", "send_keys", "Send keys to other apps"),
        ("toggle", "no_focus", "Don't steal focus while typing"),
        ("toggle", "on_top", "Always on top"),
        ("toggle", "splash", "Startup animation"),
        ("slider", "anim_speed", "Animation speed", 0.5, 2.0, lambda v: "%.2gx" % v, 0.05),
    ]),
    ("Editor", [
        ("dropdown", "snap_angle", lambda: [(a, "Hold Shift to snap rotation to %d°" % a)
                                            for a in (1, 5, 10, 15, 30, 45, 90)]),
        ("toggle", "camera_faces_me", "Camera faces me"),
        ("slider", "element_opacity", "Element opacity", 0.3, 1.0, _pct, 0.05),
    ]),
    ("Extras", [
        ("toggle", "show_camera", "Show camera image"),
        ("slider", "window_size", "Window size", 0.3, 1.0, _pct, 0.05),
        ("slider", "det_conf", "Detection strictness", 0.3, 0.9, _pct, 0.05),
        ("toggle", "show_reset_icons", "Show reset-to-default buttons"),
        ("button", "reset_all", "Reset all settings"),
        ("button", "reset_layout", "Reset element layout"),
    ]),
]


class SettingsPanel(QWidget):
    action = Signal(str)   # reset_all / reset_layout / startup_toggled

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.s = 1.0
        self.page = 0
        self.info_text = ""
        self.effect = QGraphicsOpacityEffect(self)
        self.effect.setOpacity(1.0)
        self.effect.setEnabled(False)
        self.setGraphicsEffect(self.effect)
        self.pages = []
        self.controls = {}
        self.resets = {}       # key -> (ResetIcon, [config keys])
        self.labels = {}       # key -> its label (to grey out)
        self._anims = []
        self._swipe = None     # page swiping state
        cfg.changed.connect(self._on_cfg)

    def set_opacity(self, op):
        if op >= 0.999:
            self.effect.setEnabled(False)
        else:
            self.effect.setEnabled(True)
            self.effect.setOpacity(max(0.0, op))

    def rebuild(self, s, size):
        self.s = s
        self.resize(size)
        for a in self._anims:
            a.stop()
        self._anims = []
        for c in self.children():
            if isinstance(c, QWidget):
                c.hide()
                c.deleteLater()
        self.info_label = None
        self.pages, self.controls, self.resets, self.labels = [], {}, {}, {}
        mult = 1.0 / max(0.25, self.cfg["anim_speed"])
        for title, rows in PAGES:
            pg = QWidget(self)
            pg.resize(size)
            self._build_page(pg, rows, s, mult)
            for child in pg.findChildren(QWidget):
                # buttons/toggles/dropdowns/labels can start a swipe; sliders and text boxes can't
                if not isinstance(child, (Slider, QLineEdit, XYField, TextField)) and not child.property("no_swipe"):
                    child.installEventFilter(self)
            pg.move(0 if len(self.pages) == self.page else size.width() * 2, 0)
            pg.show()
            self.pages.append(pg)
        self._refresh_resets(instant=True)
        self._refresh_enabled()
        self.pager = Pager(s, len(PAGES), self.page, self)
        self.pager.move(int(46 * s), int(size.height() - 84 * s))
        self.pager.changed.connect(self._go)
        self.pager.show()
        self.title = QLabel(PAGES[self.page][0], self)
        self.title.setStyleSheet("color: rgba(255,255,255,170); font-family:'%s'; font-size:%dpx;"
                                 % (theme.FONT_UI, max(9, int(17 * s))))
        self.title.move(int(46 * s + self.pager.width() + 18 * s), int(size.height() - 84 * s + 11 * s))
        self.title.resize(int(300 * s), int(22 * s))
        self.title.show()
        self.info_label = QLabel(self.info_text, self)
        self.info_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.info_label.setStyleSheet("color: rgba(255,255,255,170); font-family:'%s'; font-size:%dpx;"
                                      % (theme.FONT_UI, max(9, int(15 * s))))
        self.info_label.setGeometry(int(size.width() - 46 * s - 400 * s), int(size.height() - 84 * s + 10 * s),
                                    int(400 * s), int(22 * s))
        self.info_label.show()

    def _label(self, parent, text, s, x, y, h):
        lab = QLabel(text, parent)
        lab.setStyleSheet("color:white; font-family:'%s'; font-size:%dpx; background:transparent;"
                          % (theme.FONT_UI, max(9, int(22 * s))))
        lab.move(int(x), int(y))
        lab.resize(int(self.width() - x - 20 * s), int(h))
        return lab

    def _add_reset(self, pg, name, keys, x, y_center, s, mult):
        r = ResetIcon(s, pg)
        r.vis.w.anim_mult = mult
        r.move(int(x), int(y_center - r.height() / 2))
        r.clicked.connect(lambda ks=keys: self._reset_keys(ks))
        self.resets[name] = (r, keys)

    def _build_page(self, pg, rows, s, mult):
        x0 = 46 * s
        y = 58 * s
        gap = 9 * s
        cfg = self.cfg
        rx = x0 + 528 * s + 22 * s     # column for the reset-to-default icons
        for row in rows:
            kind = row[0]
            if kind == "toggle":
                key, text = row[1], row[2]
                t = Toggle(s, bool(cfg[key]), pg)
                t.anim_mult = mult
                t.move(int(x0), int(y + 7 * s))
                t.toggled.connect(lambda v, k=key: self._set(k, v))
                lab = self._label(pg, text, s, x0 + t.width() + 32 * s, y, 60 * s)
                lab.resize(int(rx - x0 - t.width() - 36 * s), int(60 * s))
                self.controls[key] = t
                self.labels[key] = lab
                self._add_reset(pg, key, [key], rx, y + 30 * s, s, mult)
                y += 60 * s + gap
            elif kind == "xy":
                f = XYField(s, cfg[row[1]], cfg[row[2]], parent=pg)
                f.move(int(x0), int(y))
                f.changed.connect(lambda a, b: (self.cfg.set("startup_x", a), self.cfg.set("startup_y", b)))
                self.controls["xy"] = f
                self._add_reset(pg, "xy", [row[1], row[2]], rx, y + 26 * s, s, mult)
                y += 52 * s + gap
            elif kind == "dropdown":
                key, opts = row[1], row[2]()
                d = Dropdown(s, opts, cfg[key], parent=pg)
                d.anim_mult = mult
                d.move(int(x0), int(y))
                d.changed.connect(lambda v, k=key: self._set(k, v))
                self.controls[key] = d
                self._add_reset(pg, key, [key], rx, y + 26 * s, s, mult)
                y += 52 * s + gap
            elif kind == "text":
                key, placeholder = row[1], row[2]
                tf = TextField(s, cfg[key], placeholder, parent=pg)
                tf.move(int(x0), int(y))
                tf.changed.connect(lambda v, k=key: self._set(k, v))
                tf.setEnabled(cfg["camera_index"] == "url")
                self.controls[key] = tf
                self._add_reset(pg, key, [key], rx, y + 26 * s, s, mult)
                y += 52 * s + gap
            elif kind == "slider":
                key, text, lo, hi, fmt, step = row[1:]
                lab = self._label(pg, text, s, x0 + 6 * s, y, 40 * s)
                lab.setProperty("no_swipe", True)   # the whole slider row is for sliding, not swiping
                sl = Slider(s, lo, hi, cfg[key], fmt, step, parent=pg)
                sl.move(int(x0 + 528 * s - sl.width()), int(y + 2 * s))
                sl.valueChanged.connect(lambda v, k=key: self._set(k, v))
                self.controls[key] = sl
                self._add_reset(pg, key, [key], rx, y + 19 * s, s, mult)
                y += 54 * s + gap
            elif kind == "note":
                lab = QLabel(row[1], pg)
                lab.setWordWrap(True)
                lab.setStyleSheet("color: rgba(255,255,255,200); font-family:'%s'; font-size:%dpx; background:transparent;"
                                  % (theme.FONT_UI, max(9, int(15 * s))))
                lab.setGeometry(int(x0 + 4 * s), int(y), int(528 * s), int(66 * s))
                lab.setAlignment(Qt.AlignTop | Qt.AlignLeft)
                y += 66 * s + gap
            elif kind == "button":
                b = PillButton(s, row[2], 260, parent=pg)
                b.move(int(x0), int(y))
                b.clicked.connect(lambda a=row[1]: self.action.emit(a))
                y += 46 * s + gap + 4 * s

    def _add_sound(self):
        """Pick any audio file (mp3, wav, ...) and copy it into your HandKeys sounds folder."""
        import shutil
        from PySide6.QtWidgets import QFileDialog
        from .system import AUDIO_EXTS, user_sounds_dir
        pattern = " ".join("*" + e for e in AUDIO_EXTS)
        path, _ = QFileDialog.getOpenFileName(self.window(), "Choose a key press sound",
                                              os.path.expanduser("~"), "Audio files (%s)" % pattern)
        if path:
            name = os.path.basename(path)
            try:
                shutil.copy2(path, os.path.join(user_sounds_dir(), name))
            except OSError:
                name = None
            if name:
                self.cfg.set("sound_file", name)
                if not self.cfg["sound"]:
                    self.cfg.set("sound", True)
        self.rebuild(self.s, self.size())     # refresh the list (and undo the "Add…" selection)

    def set_info(self, text):
        self.info_text = text
        lab = getattr(self, "info_label", None)
        if lab is not None:
            try:
                lab.setText(text)
            except RuntimeError:
                pass

    def _set(self, key, value):
        if key == "sound_file" and value == "__add__":
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._add_sound)     # open the file picker after the menu closes
            return
        if key == "camera_index" and value == "rescan":
            from PySide6.QtCore import QTimer
            from .vision import list_cameras
            list_cameras(refresh=True)
            QTimer.singleShot(0, lambda: self.rebuild(self.s, self.size()))
            return
        self.cfg.set(key, value)
        if key == "startup_pos" and value:
            self.action.emit("startup_toggled")

    def set_xy(self, x, y):
        f = self.controls.get("xy")
        if f is not None:
            f.set_values(x, y)

    def _reset_keys(self, keys):
        self.cfg.reset(keys)        # emits changed -> controls + icons update in _on_cfg

    def _on_cfg(self, key):
        c = self.controls.get(key)
        try:
            if c is not None and hasattr(c, "set_value"):
                c.set_value(self.cfg[key])
            if key == "better_tracking":
                self._refresh_enabled()
            if key == "camera_index" and "camera_url" in self.controls:
                self.controls["camera_url"].setEnabled(self.cfg[key] == "url")
            if key in ("startup_x", "startup_y") and "xy" in self.controls:
                self.controls["xy"].set_values(self.cfg["startup_x"], self.cfg["startup_y"])
            self._refresh_resets()
        except RuntimeError:   # widgets being rebuilt
            pass

    # settings that only matter when another one is on: greyed out otherwise
    DEPENDS = {"touch_only": "better_tracking"}

    def _refresh_enabled(self):
        for key, parent in self.DEPENDS.items():
            on = bool(self.cfg[parent])
            c, lab = self.controls.get(key), self.labels.get(key)
            if c is not None:
                c.setEnabled(on)
                c.update()
            if lab is not None:
                lab.setStyleSheet("color: rgba(255,255,255,%d); font-family:'%s'; font-size:%dpx; background:transparent;"
                                  % (255 if on else 110, theme.FONT_UI, max(9, int(22 * self.s))))

    def _refresh_resets(self, instant=False):
        show = bool(self.cfg["show_reset_icons"])
        for name, (icon, keys) in self.resets.items():
            changed = any(self.cfg[k] != DEFAULTS[k] for k in keys)
            if name == "show_reset_icons":   # its own icon always works, so you can turn them back on
                icon.set_shown(changed, instant)
            else:
                icon.set_shown(show and changed, instant)

    def _go(self, i):
        """Slide to page i, starting from wherever the pages are right now (works mid-swipe)."""
        self.page = i
        w = self.width()
        ms = int(380 / max(0.25, self.cfg["anim_speed"]))
        for a in self._anims:
            a.stop()
        self._anims = []
        for j, pg in enumerate(self.pages):
            end = QPoint((j - i) * w, 0)
            if abs(j - i) > 1 and abs(pg.x()) >= w:
                pg.move(end)       # far away pages just jump, nobody sees them
                continue
            if pg.pos() == end:
                continue
            a = QPropertyAnimation(pg, b"pos", self)
            a.setDuration(ms)
            a.setEasingCurve(QEasingCurve.OutCubic if self._swipe is not None else QEasingCurve.InOutCubic)
            a.setStartValue(pg.pos())
            a.setEndValue(end)
            a.start()
            self._anims.append(a)
        self.title.setText(PAGES[i][0])

    # ------------------------------------------------------------ swiping between pages
    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
            self._swipe_press(e.globalPosition())
            return False                       # let the button see the press
        if t == QEvent.MouseMove and self._swipe is not None:
            return self._swipe_move(e.globalPosition())
        if t == QEvent.MouseButtonRelease and self._swipe is not None:
            return self._swipe_release(e.globalPosition())   # eat the click if it was a swipe
        return False

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        w = self.childAt(e.position().toPoint())
        while w is not None and w is not self:
            if w.property("no_swipe") or isinstance(w, (Slider, Pager)):
                return                   # slider rows and the page dots never swipe
            w = w.parentWidget()
        self._swipe_press(e.globalPosition())

    def mouseMoveEvent(self, e):
        if self._swipe is not None:
            self._swipe_move(e.globalPosition())

    def mouseReleaseEvent(self, e):
        if self._swipe is not None:
            self._swipe_release(e.globalPosition())

    def _swipe_press(self, gpos):
        import time
        self._swipe = {"start": QPointF(gpos), "active": False, "t": time.perf_counter(), "last": QPointF(gpos),
                       "vel": 0.0}

    def _swipe_move(self, gpos):
        import time
        sw = self._swipe
        dx = gpos.x() - sw["start"].x()
        dy = gpos.y() - sw["start"].y()
        if not sw["active"]:
            if abs(dx) > 10 * max(self.s, 0.6) and abs(dx) > abs(dy) * 1.3:
                sw["active"] = True
                for a in self._anims:
                    a.stop()
                self._anims = []
                self.setCursor(Qt.ClosedHandCursor)
            else:
                return False
        now = time.perf_counter()
        dt = max(1e-3, now - sw["t"])
        sw["vel"] = 0.7 * sw["vel"] + 0.3 * (gpos.x() - sw["last"].x()) / dt
        sw["t"], sw["last"] = now, QPointF(gpos)
        w = self.width()
        n = len(self.pages)
        # rubber band at the first / last page
        if (self.page == 0 and dx > 0) or (self.page == n - 1 and dx < 0):
            dx *= 0.35
        for j, pg in enumerate(self.pages):
            if abs(j - self.page) <= 1:
                pg.move(int((j - self.page) * w + dx), 0)
        self.pager.dot.v = max(0.0, min(n - 1.0, self.page - dx / w))
        self.pager.update()
        return True

    def _swipe_release(self, gpos):
        sw, self._swipe = self._swipe, None
        if not sw["active"]:
            return False                       # just a click: let the button handle it
        self.unsetCursor()
        w = self.width()
        dx = gpos.x() - sw["start"].x()
        target = self.page
        if dx < -w * 0.2 or sw["vel"] < -900:
            target = min(len(self.pages) - 1, self.page + 1)
        elif dx > w * 0.2 or sw["vel"] > 900:
            target = max(0, self.page - 1)
        self._swipe = {"active": True}         # tells _go to use a gentle ease-out
        if target != self.pager.index:
            self.pager.set_index(target)       # -> _go
        else:
            self._go(target)
        self.pager.dot.to(target)
        self._swipe = None
        return True
