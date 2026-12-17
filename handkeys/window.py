"""The main window: one custom-painted canvas so every element can animate across panels."""
import math
import time

from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QWidget

from . import __version__, theme
from .config import DEFAULTS
from .engine import Engine, KeyOutput, State
from .layouts import DEFAULT_WIDTH, LAYOUTS, Element, default_rect, paint_layout
from .settings_ui import SettingsPanel, styled_menu
from .system import Sound, reassert_topmost, set_no_activate, set_topmost
from .theme import BLUE, BLUE_LIGHT, CARD, GREY, INK, WHITE, lerp, lerp_color, white
from .vision import HAND_CONNECTIONS, VisionThread

KB, ED, SET = 0, 1, 2
NAV_ICONS = ("keyboard", "edit", "settings")
CARD_KINDS = ("keyboard", "trackpad", "numpad")
DESIGN_H = 621.0        # design height of the window (main box is 555 tall)
MAIN_H = 555.0


def lerp_rect(a: QRectF, b: QRectF, t: float) -> QRectF:
    return QRectF(lerp(a.x(), b.x(), t), lerp(a.y(), b.y(), t), lerp(a.width(), b.width(), t),
                  lerp(a.height(), b.height(), t))


class Tweens:
    """Animates named float values; one precise timer drives every UI animation."""

    def __init__(self, widget, on_tick):
        self.v, self.active = {}, {}
        self.speed = 1.0
        self.on_tick = on_tick
        self.timer = QTimer(widget)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(7)
        self.timer.timeout.connect(self.tick)

    def get(self, k, default=0.0):
        return self.v.get(k, default)

    def set(self, k, val):
        self.v[k] = val
        self.active.pop(k, None)

    def to(self, k, target, ms, ease=QEasingCurve.OutCubic, start=None, done=None):
        cur = self.v.get(k, target) if start is None else start
        self.v[k] = cur
        dur = ms / 1000.0 / max(0.1, self.speed)
        if dur <= 0 or (cur == target and start is None):
            self.v[k] = target
            self.active.pop(k, None)
            if done:
                done()
            return
        self.active[k] = (cur, target, time.perf_counter(), dur, QEasingCurve(ease), done)
        if not self.timer.isActive():
            self.timer.start()

    def busy(self, k):
        return k in self.active

    def tick(self):
        now = time.perf_counter()
        finished = []
        for k, (a, b, t0, dur, curve, _) in list(self.active.items()):
            p = min(1.0, (now - t0) / dur)
            self.v[k] = a + (b - a) * curve.valueForProgress(p)
            if p >= 1.0:
                finished.append(k)
        for k in finished:
            item = self.active.pop(k, None)
            if item and item[5]:
                item[5]()
        if not self.active:
            self.timer.stop()
        self.on_tick()


class Geom:
    """All panel rectangles, computed from the scale s and the camera aspect ratio."""

    def __init__(self, s, aspect):
        self.s, self.aspect = s, aspect
        self.t = max(s, 1.1) * 0.85   # editor toolbar scale: never tinier than this
        self.rail = QRectF(26 * s, 33 * s, 125 * s, 355 * s)
        self.nav = [QPointF(88.5 * s, (99 + 114 * i) * s) for i in range(3)]
        self.main = QRectF(172 * s, 33 * s, MAIN_H * aspect * s, MAIN_H * s)
        rx = self.main.right() + 24 * s
        self.pill = QRectF(rx, 28 * s, 290 * s, 76 * s)
        self.right = QRectF(rx, 120 * s, 290 * s, self.main.bottom() - 120 * s)
        self.pill_btn = {"eye": QPointF(rx + 48 * s, 66 * s), "refresh": QPointF(rx + 104 * s, 66 * s),
                         "pin": QPointF(rx + 160 * s, 66 * s), "close": QPointF(rx + 244 * s, 66 * s)}
        self.divider_x = rx + 202 * s
        self.cards = [QRectF(rx + 20 * s, self.right.y() + (16 + 148 * i) * s, 250 * s, 140 * s) for i in range(3)]
        self.grip = QRectF((88.5 - 59) * s, (DESIGN_H - 87 - 43) * s, 118 * s, 86 * s)   # window drag handle

    @staticmethod
    def size_for(s, aspect):
        return QSize(int(round((516 + MAIN_H * aspect) * s)), int(round(DESIGN_H * s)))


class MainWindow(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setWindowTitle("HandKeys")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)

        self.page = KB
        self.tw = Tweens(self, self._on_tick)
        self.tw.speed = cfg["anim_speed"]
        for k, v in (("nav", 0), ("main_white", 1), ("op0", 1), ("op1", 0), ("op2", 0), ("right_vis", 1),
                     ("cam_dim", 0), ("pulse", 1), ("slide", 0), ("cam_show", 1 if cfg["show_camera"] else 0),
                     ("morph", 0), ("win_op", 0)):
            self.tw.set(k, v)

        self.cam_w, self.cam_h = cfg["last_cam_w"], cfg["last_cam_h"]
        self.elements = []
        self._load_elements()

        self.frame = None
        self.hands = []
        self.fps = 0.0
        self.status = "Starting camera…"
        self.state = State()
        self.flash = {}           # (element id, key index) -> time pressed
        self.hover = None         # name of hovered control
        self.drag = None
        self._el_cache = {}
        self.vision = None
        self._win_anim = None
        self.warp = None          # surface tracking: anchor frame -> current frame
        self.anchor_epoch = 0
        self.calib = None         # touch calibration in progress
        self.selected = None      # id of the element selected in the editor (shows its toolbar)

        self.sound = Sound()
        self.sound.load(cfg["sound_file"], cfg["volume"])
        self.engine = Engine(cfg, KeyOutput(), on_press=self._on_press)
        self.engine.elements = self.elements

        self.settings = SettingsPanel(cfg, self)
        self.settings.hide()
        self.settings.action.connect(self._on_settings_action)

        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.setInterval(120)
        self._rebuild_timer.timeout.connect(self._rebuild_settings)
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(350)
        self._restart_timer.timeout.connect(self.start_vision)

        # start size/position
        s = self._fit_scale(self.cam_w / self.cam_h)
        self.g = Geom(s, self.cam_w / self.cam_h)
        size = Geom.size_for(s, self.cam_w / self.cam_h)
        scr = self._screen_rect()
        if cfg["startup_pos"]:
            pos = (cfg["startup_x"], cfg["startup_y"])
        else:
            pos = (scr.x() + (scr.width() - size.width()) // 2, scr.y() + (scr.height() - size.height()) // 2)
        self.setGeometry(int(pos[0]), int(pos[1]), size.width(), size.height())

        cfg.changed.connect(self._on_cfg)
        self.setWindowOpacity(0.0)
        # keep "always on top" alive even if another app or a window update knocks it down
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(1500)
        self._top_timer.timeout.connect(lambda: self.cfg["on_top"] and reassert_topmost(self, True))
        self._top_timer.start()

    # ================================================================ setup helpers
    def _screen_rect(self):
        scr = self.screen() or QGuiApplication.primaryScreen()
        return scr.availableGeometry()

    def _fit_scale(self, aspect):
        scr = self._screen_rect()
        fit = min(scr.width() * 0.94 / (516 + MAIN_H * aspect), scr.height() * 0.9 / DESIGN_H)
        return max(0.3, fit * self.cfg["window_size"])

    def _load_elements(self):
        data = self.cfg["elements"]
        self.elements.clear()
        if data:
            try:
                self.elements.extend(Element.from_dict(d) for d in data)
            except (KeyError, TypeError, ValueError):
                self.elements.clear()
        if not data or not self.elements:
            x, y, w, h = default_rect("keyboard", self.cam_w / self.cam_h)
            self.elements.append(Element.from_rect("keyboard", x, y, w, h, self.cfg["camera_faces_me"]))
            self._save_elements()

    def _save_elements(self):
        self.cfg.set("elements", [e.to_dict() for e in self.elements], quiet=True)

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_shown_once", False):
            self._shown_once = True          # only once (pinning re-shows the window)
            QTimer.singleShot(0, self._first_show)

    def _first_show(self):
        self._rebuild_settings()
        self._apply_focus_mode()
        if self.cfg["on_top"]:
            set_topmost(self, True)
            self._apply_focus_mode()
        self.tw.to("win_op", 1.0, 380, QEasingCurve.OutCubic, start=0.0)
        if self.vision is None:          # the splash screen may have started the camera already
            self.start_vision()

    # ================================================================ camera
    def bake_anchor(self):
        """Keep elements exactly where they are now and start following the surface from here."""
        for el in self.elements:
            el.bake()
        self.warp = None
        self.anchor_epoch += 1
        if self.vision is not None:
            self.vision.reset_anchor(self.anchor_epoch)

    def start_vision(self):
        if self.vision is not None:
            self.vision.frame_ready.disconnect()
            self.vision.stop()
        self.bake_anchor()
        try:
            rw, rh = (int(x) for x in str(self.cfg["resolution"]).split("x"))
        except ValueError:
            rw, rh = 1280, 720
        src = self.cfg["camera_index"]
        source = str(self.cfg["camera_url"]).strip() if src == "url" else int(src)
        self.vision = VisionThread(source, (rw, rh), 2 if self.cfg["two_hands"] else 1,
                                   self.cfg["det_conf"], self.cfg["mirror"])
        self.vision.anchor = bool(self.cfg["anchor"])
        self.vision.reset_anchor(self.anchor_epoch)
        self.vision.frame_ready.connect(self._on_frame)
        self.vision.camera_info.connect(self._on_camera_info)
        self.vision.status.connect(self._on_status)
        self._send_display_size()
        self.vision.start()

    def _send_display_size(self):
        if self.vision is not None:
            dpr = self.devicePixelRatioF()
            self.vision.set_display_size(self.g.main.width() * dpr, self.g.main.height() * dpr)

    def _on_status(self, text):
        self.status = text
        self.update()

    def _on_camera_info(self, w, h):
        if (w, h) != (self.cam_w, self.cam_h):
            self.cam_w, self.cam_h = w, h
            self.cfg.set("last_cam_w", w, quiet=True)
            self.cfg.set("last_cam_h", h, quiet=True)
            self.animate_window_size()

    def _on_frame(self, img, hands, fps, surface=None, epoch=0):
        self.frame, self.hands, self.fps = img, hands, fps
        if self.cfg["anchor"] and surface is not None and epoch == self.anchor_epoch:
            n = surface
            self.warp = QTransform(n[0], n[3], n[6], n[1], n[4], n[7], n[2], n[5], n[8])
            for el in self.elements:
                el.warp = self.warp
            if self.vision is not None:
                rects = []
                for el in self.elements:
                    b = el.bbox(1.0, 1.0)
                    rects.append((b.left(), b.top(), b.right(), b.bottom()))
                self.vision.set_focus(rects)
        now = time.perf_counter()
        self.engine.aspect = self.cam_w / self.cam_h
        scr = self._screen_rect()
        self.engine.screen = (scr.width(), scr.height())
        typing = self.page == KB and not self.drag and self.calib is None
        self.state = self.engine.update(hands, now, typing_enabled=typing)
        if self.calib is not None:
            self._calib_step(now)
        for ev in self.state.events:
            self.flash[ev] = now
        if self.page == SET:
            self.settings.set_info("%d × %d  ·  %.0f fps  ·  %d hand%s"
                                   % (self.cam_w, self.cam_h, fps, len(hands), "" if len(hands) == 1 else "s"))
        self.update()

    def _on_press(self):
        if self.cfg["sound"]:
            self.sound.play()

    # ================================================================ window size
    def animate_window_size(self):
        aspect = self.cam_w / self.cam_h
        s = self._fit_scale(aspect)
        size = Geom.size_for(s, aspect)
        cur = self.geometry()
        c = cur.center()
        target = QRect(0, 0, size.width(), size.height())
        target.moveCenter(c)
        scr = self._screen_rect()
        target.moveLeft(max(scr.left(), min(target.left(), scr.right() - target.width())))
        target.moveTop(max(scr.top(), min(target.top(), scr.bottom() - target.height())))
        if self._win_anim:
            self._win_anim.stop()
        a = QVariantAnimation(self)
        a.setStartValue(QRectF(cur))
        a.setEndValue(QRectF(target))
        a.setDuration(int(520 / max(0.1, self.tw.speed)))
        a.setEasingCurve(QEasingCurve.InOutCubic)
        a.valueChanged.connect(lambda r: self.setGeometry(r.toRect()))
        a.start()
        self._win_anim = a

    def resizeEvent(self, e):
        aspect = self.cam_w / self.cam_h
        s = self.height() / DESIGN_H
        self.g = Geom(s, aspect)
        self._el_cache.clear()
        self._send_display_size()
        self._sync_settings_geom()
        self._rebuild_timer.start()
        super().resizeEvent(e)

    def _rebuild_settings(self):
        self.settings.rebuild(self.g.s, self.g.main.size().toSize())
        self._sync_settings_geom()

    def _sync_settings_geom(self):
        m = self.g.main
        op = self.tw.get("op2")
        off = (1.0 - op) * 26 * self.g.s
        self.settings.setGeometry(int(m.x()), int(m.y() + off), int(m.width()), int(m.height()))
        self.settings.set_opacity(op)
        vis = op > 0.01
        if vis != self.settings.isVisible():
            self.settings.setVisible(vis)

    # ================================================================ pages
    def go(self, page):
        if page == self.page or self.drag:
            return
        old, self.page = self.page, page
        tw = self.tw
        tw.to("nav", page, 520, QEasingCurve.OutCubic)
        tw.to("main_white", 0.0 if page == SET else 1.0, 460, QEasingCurve.InOutCubic)
        tw.to("pulse", 1.0, 560, QEasingCurve.InOutSine, start=0.0)
        for i in range(3):
            tw.to("op%d" % i, 1.0 if i == page else 0.0, 420 if i == page else 260, QEasingCurve.OutCubic)
        tw.to("slide", 0.0, 520, QEasingCurve.OutCubic, start=(30.0 if page > old else -30.0))
        tw.to("right_vis", 0.0 if page == SET else 1.0, 440, QEasingCurve.InOutCubic)
        tw.to("cam_dim", 0.55 if page == ED else 0.0, 420)
        self._apply_focus_mode()
        if page != KB:
            self.engine.release_all()
        if page == SET:
            self.settings.raise_()

    def _apply_focus_mode(self):
        set_no_activate(self, self.page == KB and self.cfg["no_focus"])

    def _on_tick(self):
        self._sync_settings_geom()
        wo = self.tw.get("win_op", 1.0)
        if abs(self.windowOpacity() - wo) > 0.001:
            self.setWindowOpacity(wo)
        self.update()

    # ================================================================ settings reactions
    def _on_cfg(self, key):
        v = self.cfg[key]
        if key == "anchor":
            self.bake_anchor()
            if self.vision is not None:
                self.vision.anchor = bool(v)
        elif key == "mirror":
            self.bake_anchor()
            if self.vision is not None:
                self.vision.mirror = v
            for el in self.elements:
                q = [(1 - x, y) for x, y in el.quad]
                el.quad = [q[1], q[0], q[3], q[2]]
            self._save_elements()
        elif key in ("camera_index", "resolution", "two_hands", "det_conf"):
            self._restart_timer.start()
        elif key == "camera_url":
            if self.cfg["camera_index"] == "url":
                self._restart_timer.start()
        elif key == "show_camera":
            self.tw.to("cam_show", 1.0 if v else 0.0, 380)
        elif key in ("sound_file", "volume"):
            self.sound.load(self.cfg["sound_file"], self.cfg["volume"])
        elif key == "sound" and v:
            self.sound.load(self.cfg["sound_file"], self.cfg["volume"])
            self.sound.play()
        elif key == "on_top":
            set_topmost(self, v)
            self._apply_focus_mode()     # the native window was recreated: re-apply no-focus mode
        elif key == "no_focus":
            self._apply_focus_mode()
        elif key == "better_tracking" and not v:
            self.engine.release_all()
        elif key == "anim_speed":
            self.tw.speed = v
        elif key == "window_size":
            self.animate_window_size()
        self.update()

    def _on_settings_action(self, action):
        if action == "reset_all":
            keep = ("elements", "last_cam_w", "last_cam_h")
            self.cfg.reset([k for k in DEFAULTS if k not in keep])
            self._rebuild_settings()
        elif action == "reset_layout":
            self.bake_anchor()
            self.cfg.set("elements", None, quiet=True)
            self._load_elements()
            for el in self.elements:
                self.tw.to("el:" + el.id, 1.0, 400, start=0.0)
        elif action == "calibrate":
            self.go(KB)
            self.engine.release_all()
            self.calib = {"phase": 0, "t0": time.perf_counter() + 0.5, "hover": {}, "touch": {}}
        elif action == "startup_toggled":
            p = self.pos()
            self.cfg.set("startup_x", p.x())
            self.cfg.set("startup_y", p.y())
            self.settings.set_xy(p.x(), p.y())

    # ================================================================ touch calibration
    CALIB = [("hover", "Hold your fingers just ABOVE the keys", 2.2, False),
             ("hover", "Keep them hovering…", 1.6, True),
             ("touch", "Now REST your fingertips on the keys", 2.2, False),
             ("touch", "Keep them touching…", 1.6, True)]

    def _calib_step(self, now):
        c = self.calib
        if c["phase"] >= len(self.CALIB):
            if now - c["t0"] > 1.6:
                self.calib = None
            return
        kind, _, length, capture = self.CALIB[c["phase"]]
        if capture and now >= c["t0"]:
            labels = {h.label for h in self.hands}
            for key, d in self.engine.last_d.items():
                if key[0] in labels:
                    c[kind].setdefault("%s:%s" % key, []).append(d)
            for key, p3 in self.engine.last_tip3d.items():
                if key[0] in labels and key[1] != "thumb":
                    c.setdefault(kind + "_3d", []).append(p3)
            self.engine.last_tip3d.clear()
        if now - c["t0"] >= length:
            c["phase"] += 1
            c["t0"] = now
            if c["phase"] == len(self.CALIB):
                self._calib_finish()

    def _calib_finish(self):
        c = self.calib
        med = lambda xs: sorted(xs)[len(xs) // 2]
        cal, pooled = {}, {}
        for key, hov in c["hover"].items():
            tch = c["touch"].get(key, [])
            if len(hov) >= 5 and len(tch) >= 5:
                h, t = med(hov), med(tch)
                if abs(t - h) > 0.02:      # finger actually moved between hover and touch
                    cal[key] = [h, t]
                    pooled.setdefault(key.split(":")[1], []).append((h, t))
        for finger, pairs in pooled.items():
            cal["*:" + finger] = [sum(p[0] for p in pairs) / len(pairs), sum(p[1] for p in pairs) / len(pairs)]
        plane = self._fit_desk_plane(c.get("hover_3d", []), c.get("touch_3d", []))
        self.cfg.set("touch_plane", plane)
        if cal:
            self.cfg.set("touch_cal", cal)
            if not self.cfg["better_tracking"]:
                self.cfg.set("better_tracking", True)
            c["result"] = "Calibrated! Better tracking is on."
        else:
            c["result"] = "Couldn't see your fingers move. Try again with your hands in view."

    @staticmethod
    def _fit_desk_plane(hover, touch):
        """Desk plane from calibration: the fingertips while touching lie on it, and the
        hover position sits above it, which tells us which way is 'up'."""
        if len(hover) < 10 or len(touch) < 10:
            return None
        import numpy as np
        H, T = np.array(hover), np.array(touch)
        ch, ct = np.median(H, axis=0), np.median(T, axis=0)
        up = ch - ct
        h = float(np.linalg.norm(up))
        if h < 0.003:                     # hovered too close to the desk to learn anything
            return None
        n = up / h
        # the touching fingertips are spread along the desk: remove that direction from 'up'
        _, _, vt = np.linalg.svd(T - T.mean(axis=0), full_matrices=False)
        along = vt[0]
        n = n - np.dot(n, along) * along
        n /= (np.linalg.norm(n) or 1.0)
        h = float(np.dot(ch - ct, n))
        if h < 0.003:
            return None
        return {"c": [float(v) for v in ct], "n": [float(v) for v in n], "h": h}

    def _paint_calib(self, p, r):
        c = self.calib
        s = self.g.s
        now = time.perf_counter()
        p.save()
        p.setOpacity(1.0)
        path = QPainterPath()
        path.addRoundedRect(r, 50 * s, 50 * s)
        p.fillPath(path, QColor(17, 17, 40, 120))
        if c["phase"] >= len(self.CALIB):
            text, prog = c.get("result", ""), 1.0
        else:
            _, text, length, capture = self.CALIB[c["phase"]]
            prog = max(0.0, min(1.0, (now - c["t0"]) / length))
        p.setPen(WHITE)
        p.setFont(theme.font(26 * s))
        p.drawText(QRectF(r.x(), r.y() + r.height() * 0.30, r.width(), 50 * s), Qt.AlignCenter, text)
        # progress ring + step dots
        ctr = QPointF(r.center().x(), r.y() + r.height() * 0.62)
        rad = 34 * s
        p.setPen(QPen(white(0.25), 6 * s))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(ctr, rad, rad)
        p.setPen(QPen(WHITE, 6 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(ctr.x() - rad, ctr.y() - rad, rad * 2, rad * 2), 90 * 16, int(-prog * 360 * 16))
        for i in range(len(self.CALIB)):
            p.setPen(Qt.NoPen)
            p.setBrush(WHITE if i <= c["phase"] else white(0.3))
            p.drawEllipse(QPointF(ctr.x() + (i - 1.5) * 18 * s, ctr.y() + rad + 26 * s), 4 * s, 4 * s)
        p.restore()

    # ================================================================ coordinates
    def _norm(self, pos):
        m = self.g.main
        return (pos.x() - m.x()) / m.width(), (pos.y() - m.y()) / m.height()

    def _el_px_transform(self, el, r):
        t = el.transform(r.width(), r.height()) * QTransform.fromTranslate(r.x(), r.y())
        k = self.tw.get("el:" + el.id, 1.0)
        if k < 0.999:
            cx, cy = el.centroid()
            cx, cy = r.x() + cx * r.width(), r.y() + cy * r.height()
            sc = 0.85 + 0.15 * k
            t = t * QTransform(sc, 0, 0, sc, cx * (1 - sc), cy * (1 - sc))
        return t

    def _corner_px(self, el):
        m = self.g.main
        return [QPointF(m.x() + x * m.width(), m.y() + y * m.height()) for x, y in el.view_quad()]

    def _toolbar_rects(self, el):
        t = self.g.t
        m = self.g.main
        bb = el.bbox(m.width(), m.height()).translated(m.x(), m.y())
        y = bb.top() - 42 * t
        move = QRectF(bb.right() - 44 * t, y, 44 * t, 34 * t)
        pill = QRectF(move.left() - 8 * t - 82 * t, y, 82 * t, 34 * t)
        rot = QRectF(pill.left() - 8 * t - 44 * t, y, 44 * t, 34 * t)
        return pill, move, rot

    # ================================================================ hit testing
    def _hit(self, pos):
        g, s = self.g, self.g.s
        for i, c in enumerate(g.nav):
            if math.hypot(pos.x() - c.x(), pos.y() - c.y()) < 50 * s:
                return ("nav", i)
        if g.grip.contains(pos):
            return ("grip",)
        for name, c in g.pill_btn.items():
            if math.hypot(pos.x() - c.x(), pos.y() - c.y()) < 27 * s:
                return ("pill", name)
        if self.page == ED and self.tw.get("op1") > 0.5:
            for i, r in enumerate(g.cards):
                if r.contains(pos):
                    return ("card", i)
        if self.page in (KB, ED) and g.main.contains(pos):
            for el in reversed(self.elements):
                for i, c in enumerate(self._corner_px(el)):
                    if math.hypot(pos.x() - c.x(), pos.y() - c.y()) < max(16 * s, 14):
                        return ("corner", el, i)
            if self.page == ED:
                for el in reversed(self.elements):
                    if el.id != self.selected:
                        continue
                    pill, move, rot = self._toolbar_rects(el)
                    if rot.contains(pos):
                        return ("rot", el)
                    if move.contains(pos):
                        return ("move", el)
                    if pill.contains(pos):
                        return ("del" if pos.x() < pill.center().x() else "tune", el)
                for el in reversed(self.elements):
                    nx, ny = self._norm(pos)
                    if el.locate(nx, ny) is not None:
                        return ("body", el)
            return ("main",)
        if self.page == ED:   # toolbars may stick out above the main box
            for el in reversed(self.elements):
                if el.id != self.selected:
                    continue
                pill, move, rot = self._toolbar_rects(el)
                if rot.contains(pos):
                    return ("rot", el)
                if move.contains(pos):
                    return ("move", el)
                if pill.contains(pos):
                    return ("del" if pos.x() < pill.center().x() else "tune", el)
        return None

    @staticmethod
    def _hover_name(hit):
        if hit is None or hit[0] == "main":
            return None
        if hit[0] == "grip":
            return "grip"
        if hit[0] in ("corner",):
            return "corner:%s:%d" % (hit[1].id, hit[2])
        if hit[0] in ("move", "del", "tune", "body", "rot"):
            return "%s:%s" % (hit[0], hit[1].id)
        return "%s:%s" % (hit[0], hit[1])

    def _set_hover(self, name):
        if name == self.hover:
            return
        if self.hover:
            self.tw.to("hov:" + self.hover, 0.0, 180)
        self.hover = name
        if name:
            self.tw.to("hov:" + name, 1.0, 160)

    # ================================================================ mouse
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        hit = self._hit(pos)
        if hit is None:
            return
        kind = hit[0]
        if kind == "grip":
            # move the window ourselves (no OS move loop, so other clicks never get swallowed)
            self.drag = {"type": "window", "offset": e.globalPosition().toPoint() - self.pos()}
            self.setCursor(Qt.ClosedHandCursor)
        elif kind == "nav":
            self.go(hit[1])
        elif kind == "pill":
            self._pill_click(hit[1])
        elif kind == "card":
            r = self.g.cards[hit[1]]
            self.drag = {"type": "card", "kind": CARD_KINDS[hit[1]], "home": QRectF(r), "pos": QPointF(pos),
                         "grab": QPointF((pos.x() - r.x()) / r.width(), (pos.y() - r.y()) / r.height()),
                         "back": False, "idx": hit[1]}
            self.tw.set("morph", 0.0)
            self.setCursor(Qt.ClosedHandCursor)
        elif kind == "corner":
            self.drag = {"type": "corner", "el": hit[1], "i": hit[2]}
            if self.page == ED:
                self._select(hit[1])
            self.setCursor(Qt.ClosedHandCursor)
        elif kind == "main":
            if self.page == ED:
                self._select(None)       # click on empty space: deselect
        elif kind in ("move", "body"):
            self._select(hit[1])
            self.drag = {"type": "move", "el": hit[1], "last": self._norm(pos)}
            self._bring_front(hit[1])
            self.setCursor(Qt.ClosedHandCursor)
        elif kind == "rot":
            el = hit[1]
            m = self.g.main
            q = el.view_quad()
            px = [(m.x() + x * m.width(), m.y() + y * m.height()) for x, y in q]
            cx, cy = sum(x for x, _ in px) / 4, sum(y for _, y in px) / 4
            base = math.degrees(math.atan2(px[1][1] - px[0][1], px[1][0] - px[0][0]))
            self.drag = {"type": "rotate", "el": el, "q0": q, "c": (cx, cy), "base": base, "shown": base,
                         "a0": math.degrees(math.atan2(pos.y() - cy, pos.x() - cx)), "pos": QPointF(pos)}
            self._bring_front(el)
            self.setCursor(Qt.ClosedHandCursor)
            self.setFocus()
        elif kind == "del":
            self._delete(hit[1])
        elif kind == "tune":
            self._tune(hit[1], e.globalPosition().toPoint())
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        d = self.drag
        if d is None:
            hit = self._hit(pos)
            self._set_hover(self._hover_name(hit))
            if hit and hit[0] == "grip":
                self.setCursor(Qt.OpenHandCursor)
            elif hit and hit[0] in ("nav", "pill", "card", "del", "tune", "rot"):
                self.setCursor(Qt.PointingHandCursor)
            elif hit and hit[0] in ("corner", "move", "body"):
                self.setCursor(Qt.OpenHandCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return
        if d["type"] == "window":
            self.move(e.globalPosition().toPoint() - d["offset"])
            return
        if d["type"] == "rotate":
            d["pos"] = QPointF(pos)
            self._rotate_drag(bool(e.modifiers() & Qt.ShiftModifier))
            self.update()
            return
        if d["type"] == "card" and not d["back"]:
            d["pos"] = QPointF(pos)
            inside = self.g.main.adjusted(20, 20, -20, -20).contains(pos)
            target = 1.0 if inside else 0.0
            if d.get("target") != target:
                d["target"] = target
                self.tw.to("morph", target, 360, QEasingCurve.OutCubic)
        elif d["type"] == "corner":
            nx, ny = self._norm(pos)
            q = d["el"].view_quad()
            q[d["i"]] = (max(-0.05, min(1.05, nx)), max(-0.05, min(1.05, ny)))
            d["el"].set_view_quad(q)
            self._el_cache.clear()
        elif d["type"] == "move":
            nx, ny = self._norm(pos)
            lx, ly = d["last"]
            dx, dy = nx - lx, ny - ly
            el = d["el"]
            vq = el.view_quad()
            xs = [x + dx for x, _ in vq]
            ys = [y + dy for _, y in vq]
            # keep at least part of the element inside the camera image
            if max(xs) < 0.08 or min(xs) > 0.92:
                dx = 0
            if max(ys) < 0.08 or min(ys) > 0.92:
                dy = 0
            el.set_view_quad([(x + dx, y + dy) for x, y in vq])
            d["last"] = (nx, ny)
        self.update()

    def mouseReleaseEvent(self, e):
        d = self.drag
        if d is None:
            return
        self.setCursor(Qt.ArrowCursor)
        if d["type"] == "window":
            self.drag = None
            if self.cfg["startup_pos"]:   # remember where you put it
                self.cfg.set("startup_x", self.x())
                self.cfg.set("startup_y", self.y())
            return
        if d["type"] == "card" and not d["back"]:
            r = self._ghost_rect()
            if self.tw.get("morph") > 0.5 and self.g.main.contains(e.position()):
                m = self.g.main
                el = Element.from_rect(d["kind"], (r.x() - m.x()) / m.width(), (r.y() - m.y()) / m.height(),
                                       r.width() / m.width(), r.height() / m.height(), self.cfg["camera_faces_me"])
                q = el.quad
                el.warp = self.warp       # from now on it sticks to the surface too
                el.set_view_quad(q)
                self.elements.append(el)
                self.tw.set("el:" + el.id, 1.0)
                self._select(el)
                self.drag = None
                self.tw.set("morph", 0.0)
                self._save_elements()
            else:   # fly back home and turn back into a card
                d["back"] = True
                d["from"] = r
                self.tw.to("morph", 0.0, 380, QEasingCurve.OutCubic)
                self.tw.to("back", 1.0, 420, QEasingCurve.OutCubic, start=0.0, done=self._end_drag)
        else:
            self.drag = None
            self._save_elements()
        self.update()

    def _rotate_drag(self, snap):
        """Rotate the dragged element around its centre (in screen pixels, so it doesn't skew)."""
        d = self.drag
        m = self.g.main
        W, H = m.width(), m.height()
        cx, cy = d["c"]
        pos = d["pos"]
        delta = math.degrees(math.atan2(pos.y() - cy, pos.x() - cx)) - d["a0"]
        ang = d["base"] + delta
        if snap:
            step = max(1, int(self.cfg["snap_angle"]))
            ang = round(ang / step) * step
            delta = ang - d["base"]
        d["shown"] = (ang + 180) % 360 - 180
        d["snapped"] = snap
        r = math.radians(delta)
        cs, sn = math.cos(r), math.sin(r)
        q = []
        for x, y in d["q0"]:
            px, py = m.x() + x * W - cx, m.y() + y * H - cy
            q.append(((cx + px * cs - py * sn - m.x()) / W, (cy + px * sn + py * cs - m.y()) / H))
        d["el"].set_view_quad(q)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Shift and self.drag and self.drag.get("type") == "rotate":
            self._rotate_drag(True)
            self.update()
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Shift and self.drag and self.drag.get("type") == "rotate":
            self._rotate_drag(False)
            self.update()
        super().keyReleaseEvent(e)

    def _end_drag(self):
        self.drag = None
        self.update()

    def leaveEvent(self, e):
        if self.drag is None:
            self._set_hover(None)

    # ================================================================ actions
    def _pill_click(self, name):
        if name == "eye":
            self.cfg.set("show_camera", not self.cfg["show_camera"])
        elif name == "pin":
            self.cfg.set("on_top", not self.cfg["on_top"])
            self.tw.to("pinpop", 1.0, 420, QEasingCurve.OutBack, start=0.6)
        elif name == "refresh":
            self.tw.to("spin", -360.0, 700, QEasingCurve.OutCubic, start=0.0)
            self.frame = None
            self.status = "Restarting camera…"
            self.start_vision()
        elif name == "close":
            self.tw.to("win_op", 0.0, 220, QEasingCurve.InCubic, done=self.close)

    def _select(self, el):
        new = el.id if el is not None else None
        if new == self.selected:
            return
        if self.selected:
            self.tw.to("sel:" + self.selected, 0.0, 180, QEasingCurve.OutCubic)
        self.selected = new
        if new:
            self.tw.to("sel:" + new, 1.0, 320, QEasingCurve.OutBack)

    def _bring_front(self, el):
        if self.elements and self.elements[-1] is not el:
            self.elements.remove(el)
            self.elements.append(el)

    def _delete(self, el):
        if self.selected == el.id:
            self._select(None)
        def remove():
            if el in self.elements:
                self.elements.remove(el)
                self._save_elements()
            self.update()
        self.tw.to("el:" + el.id, 0.0, 260, QEasingCurve.InCubic, done=remove)

    def _tune(self, el, gpos):
        m = styled_menu(self, self.g.s)
        acts = {m.addAction("Rotate 90°"): "rot90", m.addAction("Rotate 180°"): "rot180",
                m.addAction("Straighten shape"): "reset", m.addAction("Bring to front"): "front"}
        if el.kind == "trackpad":
            m.addSeparator()
            for label, attr in (("Invert left / right", "invert_x"), ("Invert up / down", "invert_y")):
                act = m.addAction(label)
                act.setCheckable(True)
                act.setChecked(getattr(el, attr))
                acts[act] = attr
        a = m.exec(gpos)
        what = acts.get(a)
        if what in ("invert_x", "invert_y"):
            setattr(el, what, not getattr(el, what))
        if what == "rot90":
            el.rotate(1)
        elif what == "rot180":
            el.rotate(2)
        elif what == "reset":
            lay = el.layout
            cx, cy = el.centroid()
            mw, mh = self.g.main.width(), self.g.main.height()
            bb = el.bbox(1, 1)
            w = bb.width()
            h = w * mw / mh * lay.h / lay.w
            vq = el.view_quad()
            flipped = vq[0][1] > vq[3][1]
            el.set_view_quad(Element.from_rect(el.kind, cx - w / 2, cy - h / 2, w, h, flipped).quad)
        elif what == "front":
            self._bring_front(el)
        if what:
            self.tw.to("el:" + el.id, 1.0, 300, start=0.6)
            self._save_elements()
        self.update()

    def closeEvent(self, e):
        self._save_elements()
        self.cfg.save()
        if self.vision is not None:
            self.vision.stop()
        super().closeEvent(e)

    # ================================================================ painting
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        s = self.g.s
        p.setPen(Qt.NoPen)
        p.setBrush(BLUE)
        p.drawRoundedRect(QRectF(self.rect()), 62 * s, 62 * s)
        self._paint_rail(p)
        self._paint_grip(p)
        self._paint_main(p)
        self._paint_pill(p)
        self._paint_right(p)
        self._paint_ghost(p)
        p.end()

    def _paint_grip(self, p):
        g, s = self.g, self.g.s
        h = self.tw.get("hov:grip")
        if self.drag and self.drag.get("type") == "window":
            h = 1.0
        r = g.grip
        sc = 1 + 0.05 * h
        rr = QRectF(r.center().x() - r.width() * sc / 2, r.center().y() - r.height() * sc / 2,
                    r.width() * sc, r.height() * sc)
        p.setPen(Qt.NoPen)
        p.setBrush(lerp_color(WHITE, QColor("#EEF1FF"), h))
        p.drawRoundedRect(rr, rr.height() / 2, rr.height() / 2)
        theme.draw_icon(p, "drag_indicator", rr.center().x(), rr.center().y(), 58 * s, INK)
        # version number, tucked under the drag handle
        p.setPen(white(0.75))
        p.setFont(theme.font(max(10.0, 15 * s)))
        p.drawText(QRectF(r.x() - 20 * s, r.bottom() + 6 * s, r.width() + 40 * s, 26 * s), Qt.AlignCenter,
                   "v" + __version__)

    def _paint_rail(self, p):
        g, s, tw = self.g, self.g.s, self.tw
        p.setPen(Qt.NoPen)
        p.setBrush(white(0.25))
        p.drawRoundedRect(g.rail, g.rail.width() / 2, g.rail.width() / 2)
        nav = tw.get("nav")
        for i, c in enumerate(g.nav):
            h = tw.get("hov:nav:%d" % i)
            r = 48 * s * (1 + 0.05 * h)
            p.setBrush(white(0.22 + 0.12 * h))
            p.drawEllipse(c, r, r)
        # the white selection circle slides between buttons
        y = lerp(g.nav[0].y(), g.nav[2].y(), nav / 2.0)
        sq = 1.0 - 0.10 * math.sin(math.pi * (nav % 1.0))   # squish while moving
        p.setBrush(WHITE)
        p.drawEllipse(QPointF(g.nav[0].x(), y), 48 * s * (2 - sq), 48 * s * sq)
        for i, c in enumerate(g.nav):
            k = max(0.0, 1.0 - abs(nav - i))
            theme.draw_icon(p, NAV_ICONS[i], c.x(), c.y(), 54 * s * (1 + 0.06 * tw.get("hov:nav:%d" % i)),
                            lerp_color(WHITE, INK, k))

    def _main_rect(self):
        m = self.g.main
        sc = 1.0 - 0.03 * math.sin(math.pi * self.tw.get("pulse", 1.0))
        return QRectF(m.center().x() - m.width() * sc / 2, m.center().y() - m.height() * sc / 2,
                      m.width() * sc, m.height() * sc), sc

    def _paint_main(self, p):
        g, s, tw = self.g, self.g.s, self.tw
        r, sc = self._main_rect()
        mw = tw.get("main_white")
        path = QPainterPath()
        path.addRoundedRect(r, 50 * s * sc, 50 * s * sc)
        p.fillPath(path, lerp_color(white(0.25), WHITE, mw))
        content = max(tw.get("op0"), tw.get("op1")) * mw
        if content < 0.01:
            return
        p.save()
        p.setClipPath(path)
        cam = mw * tw.get("cam_show")
        if self.frame is not None and cam > 0.01:
            p.setOpacity(cam)
            p.drawImage(r, self.frame)
            p.setOpacity(1.0)
        dim = tw.get("cam_dim") * mw * cam
        if dim > 0.01:
            p.fillPath(path, white(dim))
        if self.frame is None or self.status:
            p.setPen(lerp_color(white(0), QColor(80, 90, 140), mw))
            p.setFont(theme.font(17 * s))
            p.drawText(QRectF(r.x(), r.bottom() - 70 * s, r.width(), 40 * s), Qt.AlignCenter,
                       self.status or "Waiting for camera…")

        slide = tw.get("slide") * s
        p.translate(0, slide * 0.4)
        self._paint_elements(p, r, content)
        handles = content
        if handles > 0.01:
            self._paint_handles(p, handles)
        if self.cfg["skeleton"]:
            self._paint_hands(p, r, content)
        for nx, ny, close in self.state.meters:   # touch meter: ring fills as the finger nears the desk
            if close <= 0.02:
                continue
            c = QPointF(r.x() + nx * r.width(), r.y() + ny * r.height())
            rad = 13 * s
            p.setOpacity(content)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(white(0.55), 3 * s))
            p.drawEllipse(c, rad, rad)
            p.setPen(QPen(BLUE, 3.5 * s, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QRectF(c.x() - rad, c.y() - rad, rad * 2, rad * 2), 90 * 16, int(-close * 360 * 16))
        for nx, ny in self.state.contacts:   # fingertips touching the surface
            p.setOpacity(content)
            p.setPen(QPen(WHITE, 2.5 * s))
            p.setBrush(BLUE)
            p.drawEllipse(QPointF(r.x() + nx * r.width(), r.y() + ny * r.height()), 9 * s, 9 * s)
        p.setOpacity(1.0)
        if self.cfg["better_tracking"] and not self.cfg["touch_cal"] and self.calib is None and self.page == KB:
            p.setPen(QColor(60, 70, 130))
            p.setFont(theme.font(15 * s))
            p.drawText(QRectF(r.x(), r.y() + 14 * s, r.width(), 26 * s), Qt.AlignCenter,
                       "Better tracking needs calibrating: Settings → Touch → Calibrate"
                       + (" (keys won't press until then)" if self.cfg["touch_only"] else ""))
        if self.calib is not None:
            self._paint_calib(p, r)
        p.restore()
        ed = tw.get("op1") * mw
        if ed > 0.01:
            p.save()
            p.translate(0, slide * 0.4)
            self._paint_toolbars(p, ed)
            p.restore()

    def _element_pixmap(self, el, latched):
        key = (el.kind, latched)
        pm = self._el_cache.get(key)
        if pm is None:
            lay = el.layout
            upx = 90.0
            pm = QPixmap(int(lay.w * upx), int(lay.h * upx))
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            q.scale(upx, upx)
            paint_layout(q, lay, 1.0, upx, latched=latched)
            q.end()
            self._el_cache[key] = pm
        return pm

    def _paint_elements(self, p, r, op):
        now = time.perf_counter()
        latched = frozenset(self.engine.latched | ({"caps"} if self.engine.caps else set()))
        base_op = op * self.cfg["element_opacity"]
        for el in self.elements:
            k = self.tw.get("el:" + el.id, 1.0)
            if k <= 0.01:
                continue
            t = self._el_px_transform(el, r)
            lay = el.layout
            pm = self._element_pixmap(el, latched)
            p.save()
            p.setOpacity(base_op * k)
            upx = pm.width() / lay.w
            p.setTransform(QTransform.fromScale(1 / upx, 1 / upx) * t, True)
            p.drawPixmap(0, 0, pm)
            p.restore()
            # live highlights / presses drawn on top
            hl = self.state.hover.get(el.id, {}) if self.page == KB else {}
            fl = {}
            for (eid, ki), t0 in list(self.flash.items()):
                a = 1.0 - (now - t0) / 0.32
                if a <= 0:
                    del self.flash[(eid, ki)]
                elif eid == el.id:
                    fl[ki] = a
            if (hl or fl) and lay.keys:
                p.save()
                p.setOpacity(op * k)
                p.setTransform(t, True)
                bb = el.bbox(r.width(), r.height())
                paint_layout(p, lay, 1.0, max(8.0, bb.width() / lay.w), highlight=hl, flash=fl,
                             latched=latched, only=set(hl) | set(fl))
                p.restore()
            if fl:
                QTimer.singleShot(16, self.update)

    def _paint_handles(self, p, op):
        s = self.g.s
        for el in self.elements:
            k = self.tw.get("el:" + el.id, 1.0)
            for i, c in enumerate(self._corner_px(el)):
                h = self.tw.get("hov:corner:%s:%d" % (el.id, i))
                if self.drag and self.drag.get("type") == "corner" and self.drag["el"] is el and self.drag["i"] == i:
                    h = 1.0
                rad = (10 + 4 * h) * s * k
                p.setOpacity(op * k)
                p.setPen(QPen(WHITE, 2.5 * s))
                p.setBrush(BLUE if i % 2 == 0 else BLUE_LIGHT)
                p.drawEllipse(c, rad, rad)
        p.setOpacity(1.0)

    def _paint_toolbars(self, p, op):
        s = self.g.s
        for el in self.elements:
            a = self.tw.get("sel:" + el.id, 0.0)
            if a <= 0.01:
                continue
            k = self.tw.get("el:" + el.id, 1.0)
            pill, move, rot = self._toolbar_rects(el)
            p.save()
            # pop in from the element's top-right corner
            ax, ay = move.right(), move.bottom()
            sc = 0.7 + 0.3 * a
            p.translate(ax, ay + (1 - a) * 10 * self.g.t)
            p.scale(sc, sc)
            p.translate(-ax, -ay)
            p.setOpacity(op * k * min(1.0, a))
            p.setPen(Qt.NoPen)
            for rr, name in ((pill, "pill"), (move, "move"), (rot, "rot")):
                if name == "pill":
                    h = max(self.tw.get("hov:del:%s" % el.id), self.tw.get("hov:tune:%s" % el.id))
                else:
                    h = self.tw.get("hov:%s:%s" % (name, el.id))
                p.setBrush(lerp_color(BLUE, QColor("#3D5CF0"), h))
                p.drawRoundedRect(rr, rr.height() / 2, rr.height() / 2)
            cy = pill.center().y()
            t = self.g.t
            theme.draw_icon(p, "delete", pill.x() + 23 * t, cy, 24 * t * (1 + 0.15 * self.tw.get("hov:del:" + el.id)), WHITE)
            theme.draw_icon(p, "tune", pill.right() - 23 * t, cy, 24 * t * (1 + 0.15 * self.tw.get("hov:tune:" + el.id)), WHITE)
            theme.draw_icon(p, "open_with", move.center().x(), cy, 24 * t * (1 + 0.15 * self.tw.get("hov:move:" + el.id)), WHITE)
            rotating = self.drag and self.drag.get("type") == "rotate" and self.drag["el"] is el
            theme.draw_icon(p, "rotate_right", rot.center().x(), cy,
                            24 * t * (1 + 0.15 * max(self.tw.get("hov:rot:" + el.id), 1.0 if rotating else 0.0)), WHITE)
            p.restore()
        d = self.drag
        if d and d.get("type") == "rotate":
            # angle bubble next to the cursor
            t = self.g.t
            txt = "%d°" % round(d["shown"]) + ("  ⇧" if d.get("snapped") else "")
            p.setOpacity(1.0)
            p.setFont(theme.font(15 * t))
            w = p.fontMetrics().horizontalAdvance(txt) + 26 * t
            bub = QRectF(d["pos"].x() + 18 * t, d["pos"].y() - 40 * t, w, 30 * t)
            p.setPen(Qt.NoPen)
            p.setBrush(INK)
            p.drawRoundedRect(bub, bub.height() / 2, bub.height() / 2)
            p.setPen(WHITE)
            p.drawText(bub, Qt.AlignCenter, txt)
        p.setOpacity(1.0)

    def _paint_hands(self, p, r, op):
        if not self.hands or op < 0.01:
            return
        s = self.g.s
        p.setOpacity(op)
        for hand in self.hands:
            pts = [QPointF(r.x() + x * r.width(), r.y() + y * r.height()) for x, y, _ in hand.pts]
            p.setPen(QPen(BLUE, 4.5 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            for a, b in HAND_CONNECTIONS:
                p.drawLine(pts[a], pts[b])
            p.setPen(QPen(BLUE, 2 * s))
            p.setBrush(WHITE)
            for i, pt in enumerate(pts):
                rad = (5.5 if i in (4, 8, 12, 16, 20) else 3.2) * s
                p.drawEllipse(pt, rad, rad)
        for nx, ny, prog in self.state.pointers:
            if prog > 0.01:
                c = QPointF(r.x() + nx * r.width(), r.y() + ny * r.height())
                rad = 15 * s
                p.setPen(QPen(BLUE, 4 * s, Qt.SolidLine, Qt.RoundCap))
                p.setBrush(Qt.NoBrush)
                p.drawArc(QRectF(c.x() - rad, c.y() - rad, rad * 2, rad * 2), 90 * 16, int(-prog * 360 * 16))
        p.setOpacity(1.0)

    def _paint_pill(self, p):
        g, s, tw = self.g, self.g.s, self.tw
        p.setPen(Qt.NoPen)
        p.setBrush(WHITE)
        p.drawRoundedRect(g.pill, g.pill.height() / 2, g.pill.height() / 2)
        p.setPen(QPen(GREY, 3 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(g.divider_x, g.pill.y() + 20 * s), QPointF(g.divider_x, g.pill.bottom() - 20 * s))
        for name, c in g.pill_btn.items():
            h = tw.get("hov:pill:" + name)
            pinned = name == "pin" and self.cfg["on_top"]
            if h > 0.01 or pinned:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(82, 113, 255, int(28 * h + (40 if pinned else 0))))
                p.drawEllipse(c, 25 * s, 25 * s)
            icon = {"eye": "visibility" if self.cfg["show_camera"] else "visibility_off",
                    "refresh": "refresh", "close": "close",
                    "pin": "keep" if self.cfg["on_top"] else "keep_outline"}[name]
            size = 42 * s * (1 + 0.08 * h)
            if name == "pin":
                size *= tw.get("pinpop", 1.0)
            theme.draw_icon(p, icon, c.x(), c.y(), size, BLUE if pinned else INK,
                            rotation=tw.get("spin") if name == "refresh" else 0.0)

    def _paint_right(self, p):
        g, s, tw = self.g, self.g.s, self.tw
        rv = tw.get("right_vis")
        if rv < 0.01:
            return
        p.save()
        p.setOpacity(rv)
        p.translate((1 - rv) * 60 * s, 0)
        r = g.right
        p.setPen(Qt.NoPen)
        p.setBrush(WHITE)
        sy = 0.92 + 0.08 * rv
        rr = QRectF(r.x(), r.y(), r.width(), r.height() * sy)
        p.drawRoundedRect(rr, 40 * s, 40 * s)
        clip = QPainterPath()
        clip.addRoundedRect(rr, 40 * s, 40 * s)
        p.setClipPath(clip)
        slide = tw.get("slide") * s
        op0, op1 = tw.get("op0"), tw.get("op1")
        if op0 > 0.01:
            p.save()
            p.setOpacity(rv * op0)
            p.translate(0, slide)
            self._paint_status(p, r)
            p.restore()
        if op1 > 0.01:
            p.save()
            p.setOpacity(rv * op1)
            p.translate(0, slide)
            self._paint_cards(p)
            p.restore()
        p.restore()

    def _paint_status(self, p, r):
        s = self.g.s
        st = self.state
        x0, w = r.x() + 24 * s, r.width() - 48 * s
        label = st.label or "–"
        # biggest size that fits: one letter is huge, combos like "Shift + A" shrink to fit
        size = 190 * s
        avail = r.width() - 36 * s
        f = theme.font(size)
        from PySide6.QtGui import QFontMetricsF
        wtxt = QFontMetricsF(f).horizontalAdvance(label)
        if wtxt > avail:
            size = max(26 * s, size * avail / wtxt)
            f = theme.font(size)
        # black = actually pressed, light grey = just hovering over that key
        p.setPen(INK if (st.pressed or not st.label) else QColor("#C3C8DA"))
        p.setFont(f)
        p.drawText(QRectF(r.x(), r.y() + 18 * s, r.width(), 230 * s), Qt.AlignCenter | Qt.TextWordWrap, label)
        if st.label and not st.pressed:
            p.setPen(QColor("#9AA0B8"))
            p.setFont(theme.font(13 * s))
            p.drawText(QRectF(r.x(), r.y() + 214 * s, r.width(), 22 * s), Qt.AlignCenter, "hovering")
        y = r.y() + 262 * s
        p.setPen(QPen(GREY, 6 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x0, y), QPointF(x0 + w, y))
        if st.progress > 0.005:
            p.setPen(QPen(BLUE, 6 * s, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x0, y), QPointF(x0 + w * st.progress, y))
        p.setPen(INK)
        p.setFont(theme.font(25 * s))
        p.drawText(QRectF(x0, y + 22 * s, w, 34 * s), Qt.AlignLeft | Qt.AlignVCenter, "Confidence")
        conf = "--" if st.confidence is None else "%d%%" % round(st.confidence * 100)
        p.drawText(QRectF(x0, y + 22 * s, w, 34 * s), Qt.AlignRight | Qt.AlignVCenter, conf)
        p.setFont(theme.font(15 * s))
        p.drawText(QRectF(x0, y + 56 * s, w, 22 * s), Qt.AlignLeft | Qt.AlignVCenter, "Other Thoughts")
        p.setFont(theme.font(17 * s, bold=True))
        p.drawText(QRectF(x0, y + 56 * s, w, 22 * s), Qt.AlignRight | Qt.AlignVCenter,
                   "  ".join(st.alternatives) if st.alternatives else "-")
        # mini keyboard
        lay = LAYOUTS["keyboard"]
        mh = w * lay.h / lay.w
        mini = QRectF(x0, r.bottom() - 30 * s - mh, w, mh)
        hl = {}
        for eid, ki in (st.keys or ([st.focus] if st.focus else [])):
            el = next((e for e in self.elements if e.id == eid), None)
            if el is not None and el.kind == "keyboard":
                hl[ki] = 1.0
        latched = frozenset(self.engine.latched | ({"caps"} if self.engine.caps else set()))
        p.save()
        p.translate(mini.topLeft())
        upu = mini.width() / lay.w
        p.scale(upu, upu)
        paint_layout(p, lay, 1.0, upu, flash=hl, latched=latched, outline=INK, accent=BLUE, mini=True)
        p.restore()

    def _paint_cards(self, p):
        s, tw = self.g.s, self.tw
        for i, r in enumerate(self.g.cards):
            h = tw.get("hov:card:%d" % i)
            dragging = self.drag and self.drag.get("type") == "card" and self.drag.get("idx") == i
            p.save()
            if dragging:
                p.setOpacity(p.opacity() * 0.35)
            sc = 1 + 0.03 * h
            rr = QRectF(r.center().x() - r.width() * sc / 2, r.center().y() - r.height() * sc / 2,
                        r.width() * sc, r.height() * sc)
            self._paint_card(p, rr, CARD_KINDS[i], h)
            p.restore()

    def _paint_card(self, p, rr, kind, hover=0.0, label_op=1.0):
        s = self.g.s
        p.setPen(Qt.NoPen)
        p.setBrush(lerp_color(CARD, QColor("#7F94FF"), hover))
        p.drawRoundedRect(rr, 30 * s, 30 * s)
        if label_op > 0.01:
            p.save()
            p.setOpacity(p.opacity() * label_op)
            p.setPen(WHITE)
            p.setFont(theme.font(27 * s))
            p.drawText(rr, Qt.AlignCenter, LAYOUTS[kind].title)
            theme.draw_icon(p, "open_with", rr.right() - 26 * s, rr.top() + 26 * s, 24 * s, WHITE)
            p.restore()

    def _ghost_rect(self):
        d = self.drag
        m = self.tw.get("morph")
        home = d["home"]
        pos = d["pos"]
        card = QRectF(pos.x() - d["grab"].x() * home.width(), pos.y() - d["grab"].y() * home.height(),
                      home.width(), home.height())
        lay = LAYOUTS[d["kind"]]
        tw_ = DEFAULT_WIDTH[d["kind"]] * self.g.main.width()
        th = tw_ * lay.h / lay.w
        target = QRectF(pos.x() - tw_ / 2, pos.y() - th / 2, tw_, th)
        r = lerp_rect(card, target, m)
        if d["back"]:
            r = lerp_rect(d["from"], home, self.tw.get("back"))
        return r

    def _paint_ghost(self, p):
        d = self.drag
        if not d or d.get("type") != "card":
            return
        s = self.g.s
        m = self.tw.get("morph")
        r = self._ghost_rect()
        lay = LAYOUTS[d["kind"]]
        p.save()
        # card body melts away while the element appears
        if m < 0.999:
            p.save()
            p.setOpacity(1 - m)
            rad = lerp(30 * s, 0.35 * r.height() / lay.h, m)
            p.setPen(Qt.NoPen)
            p.setBrush(CARD)
            p.drawRoundedRect(r, rad, rad)
            p.setOpacity(max(0.0, 1 - m * 2.2))
            p.setPen(WHITE)
            p.setFont(theme.font(27 * s))
            p.drawText(r, Qt.AlignCenter, lay.title)
            p.restore()
        if m > 0.001:
            p.translate(r.center())
            if self.cfg["camera_faces_me"]:
                p.rotate(180.0)
            p.rotate(6.0 * math.sin(math.pi * m))   # tiny wobble while it morphs
            p.scale(r.width() / lay.w, r.height() / lay.h)
            p.translate(-lay.w / 2, -lay.h / 2)
            paint_layout(p, lay, m * self.cfg["element_opacity"], r.width() / lay.w)
        p.restore()
