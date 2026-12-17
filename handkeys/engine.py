"""Turns hand landmarks into key presses / mouse movement.

Press modes
  hover : hold your index fingertip on a key until the bar fills
  tap   : tap a finger down (fast dip of the fingertip relative to its knuckle)
  pinch : point with the index finger, pinch thumb + index to press
The trackpad element moves the mouse with the index finger, pinch (or tap) clicks,
index + middle finger together scrolls. Its Left / Right buttons click like a laptop's.

Better tracking (contact mode)
  Uses MediaPipe's 3D hand model: how far each fingertip is bent below the palm.
  After a short calibration (hover, then rest your fingers) a key goes DOWN when a
  fingertip touches the surface and UP when it lifts, so you can hold keys and chord.
"""
import math
from collections import deque

TIPS = {"thumb": 4, "index": 8, "middle": 12, "ring": 16, "pinky": 20}
BASES = {"thumb": 2, "index": 5, "middle": 9, "ring": 13, "pinky": 17}
MODIFIERS = ("shift", "ctrl", "alt", "win")


class State:
    def __init__(self):
        self.label = ""
        self.progress = 0.0
        self.confidence = None
        self.alternatives = []
        self.hover = {}        # element id -> {key index: amount}
        self.pointers = []     # (nx, ny, progress)
        self.events = []       # (element id, key index)
        self.focus = None      # (element id, key index)
        self.keys = []         # every key in the current combo: [(element id, key index)]
        self.pressed = False   # True = the label is a real press, False = just hovering over it
        self.contacts = []     # (nx, ny) fingertips touching the surface (better tracking)
        self.meters = []       # (nx, ny, 0..1 how close to touching) for every fingertip (better tracking)


def _short(key):
    return _big_label(key)


class KeyOutput:
    """Sends keys / mouse events to the OS with pynput (loaded lazily)."""

    def __init__(self):
        self.kb = self.mouse = None
        try:
            from pynput import keyboard, mouse
            self._K, self._B = keyboard.Key, mouse.Button
            self.kb, self.mouse = keyboard.Controller(), mouse.Controller()
            k = self._K
            self.special = {
                "esc": k.esc, "backspace": k.backspace, "enter": k.enter, "space": k.space,
                "left": k.left, "right": k.right, "up": k.up, "down": k.down,
                "menu": getattr(k, "menu", None), "numlock": getattr(k, "num_lock", None),
                "tab": k.tab,
            }
            self.mods = {"shift": k.shift, "ctrl": k.ctrl, "alt": k.alt, "win": k.cmd}
        except Exception:
            self.kb = None

    def key(self, spec, mods, caps):
        if self.kb is None:
            return
        mods = set(mods)
        ch = None
        if len(spec) == 1 and spec.isalpha() and not ({"ctrl", "alt", "win"} & mods):
            # plain letters: work out the case ourselves (caps XOR shift)
            ch = spec.upper() if (caps != ("shift" in mods)) else spec.lower()
            mods.discard("shift")
        held = [self.mods[m] for m in ("ctrl", "alt", "win", "shift") if m in mods]
        try:
            for m in held:
                self.kb.press(m)
            if spec in self.special:
                if self.special[spec] is not None:
                    self.kb.tap(self.special[spec])
            elif len(spec) == 1:
                self.kb.tap(ch or spec)
        finally:
            for m in reversed(held):
                self.kb.release(m)

    def down(self, spec, caps, mods):
        """Hold a key down. Returns a token for up()."""
        if self.kb is None:
            return None
        try:
            if spec in self.mods:
                self.kb.press(self.mods[spec])
                return self.mods[spec]
            if spec in self.special:
                k = self.special[spec]
                if k is not None:
                    self.kb.press(k)
                return k
            if len(spec) == 1:
                ch = spec
                if spec.isalpha() and caps and "shift" not in mods and not ({"ctrl", "alt", "win"} & set(mods)):
                    ch = spec.upper()
                self.kb.press(ch)
                return ch
        except Exception:
            return None
        return None

    def up(self, token):
        if token is None:
            return
        try:
            if isinstance(token, tuple) and token[0] == "mouse":
                if self.mouse is not None:
                    self.mouse.release(token[1])
            elif self.kb is not None:
                self.kb.release(token)
        except Exception:
            pass

    def mouse_down(self, button="left"):
        if self.mouse is None:
            return None
        b = self._B.right if button == "right" else self._B.left
        self.mouse.press(b)
        return ("mouse", b)

    def move(self, dx, dy):
        if self.mouse is not None and (dx or dy):
            self.mouse.move(int(round(dx)), int(round(dy)))

    def click(self, button="left"):
        if self.mouse is not None:
            self.mouse.click(self._B.right if button == "right" else self._B.left)

    def scroll(self, dy):
        if self.mouse is not None and dy:
            self.mouse.scroll(0, dy)


class OneEuro:
    """One Euro filter: smooths a lot when moving slowly (no jitter), little when moving fast (no lag)."""

    def __init__(self, min_cutoff=1.0, beta=0.6, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x, t):
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(1e-3, t - self.t)
        self.t = t
        dx = (x - self.x) / dt
        self.dx += self._alpha(self.d_cutoff, dt) * (dx - self.dx)
        cutoff = self.min_cutoff + self.beta * abs(self.dx)
        self.x += self._alpha(cutoff, dt) * (x - self.x)
        return self.x


class _Finger:
    __slots__ = ("hist", "state", "t", "pos", "peak")

    def __init__(self):
        self.hist = deque(maxlen=12)   # (t, signal, nx, ny)
        self.state = "idle"
        self.t = 0.0
        self.pos = None
        self.peak = 0.0


class _Contact:
    __slots__ = ("ema", "on", "t", "token", "key", "pad", "moved")

    def __init__(self):
        self.ema = None
        self.on = False
        self.t = 0.0
        self.token = None      # what was pressed (for releasing)
        self.key = None        # (element, key index)
        self.pad = None        # (element id, u, v) when touching a trackpad
        self.moved = 0.0


class Engine:
    def __init__(self, cfg, output=None, on_press=None):
        self.cfg = cfg
        self.out = output
        self.on_press = on_press
        self.elements = []
        self.aspect = 16 / 9
        self.screen = (1920, 1080)
        self.latched = set()
        self.caps = False
        self.fingers = {}
        self.dwell = {}          # hand -> [eid, key, start]
        self.pinch = {}          # hand -> bool
        self.idx_hist = {}       # hand -> deque of (t, nx, ny)
        self.pad_prev = {}       # hand -> (eid, u, v, mode)
        self.pad_acc = [0.0, 0.0, 0.0]
        self.last_press = None   # (t, eid, key, conf, alts)
        self.recent = deque(maxlen=12)   # (t, eid, key, conf) of recent presses, for combos
        self.contacts = {}       # (hand, finger) -> _Contact
        self.last_d = {}         # ("Right", "index") -> raw contact value (for calibration)
        self.last_tip3d = {}     # ("Right", "index") -> fingertip in camera space (for calibration)
        self.heights = {}        # (hand, finger) -> smoothed height above the desk
        self.held_mods = set()   # modifiers physically held in contact mode
        self.pad_filters = {}    # hand -> (OneEuro u, OneEuro v) for trackpad smoothing

    # ------------------------------------------------------------ helpers
    def _hit(self, nx, ny):
        """Topmost element + key under a normalized point."""
        for el in reversed(self.elements):
            uv = el.locate(nx, ny)
            if uv is None:
                continue
            u, v = uv
            if el.kind == "trackpad":
                return el, el.layout.key_at(u, v), u, v   # a Left/Right button, or None on the surface
            k = el.layout.key_at(u, v)
            if k is None:
                k = el.layout.nearest(u, v, 1)[0]
                kk = el.layout.keys[k]
                if math.hypot(max(abs(u - kk.cx) - kk.w / 2, 0), max(abs(v - kk.cy) - kk.h / 2, 0)) > 0.12:
                    continue
            return el, k, u, v
        return None, None, 0, 0

    def _conf(self, el, k, u, v, score=1.0):
        key = el.layout.keys[k]
        e = max(abs(u - key.cx) / (key.w / 2), abs(v - key.cy) / (key.h / 2))
        return max(0.05, min(1.0, (1.0 - 0.55 * min(e, 1.3) ** 2) * (0.6 + 0.4 * score)))

    def _alts(self, el, k, u, v):
        return [_short(el.layout.keys[i]) for i in el.layout.nearest(u, v, 4) if i != k][:3]

    def _scale(self, pts):
        x0, y0, _ = pts[0]
        x9, y9, _ = pts[9]
        return max(1e-3, math.hypot((x0 - x9) * self.aspect, y0 - y9))

    def contact_ready(self):
        return bool(self.cfg["better_tracking"]) and bool(self.cfg["touch_cal"])

    def _tips_3d(self, hand):
        """Fingertip positions in camera space (metres), from the 3D hand model + where it is in the
        image (OpenCV solvePnP with a typical webcam lens). Used to know how high above the desk a
        fingertip is."""
        if not hand.world:
            return None
        try:
            import cv2
            import numpy as np
        except ImportError:
            return None
        W = 1280.0
        H = W / self.aspect
        f = 0.9 * W
        K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]], dtype=np.float64)
        obj = np.array(hand.world, dtype=np.float64)
        img = np.array([(x * W, y * H) for x, y, _ in hand.pts], dtype=np.float64)
        try:
            ok, rvec, tvec = cv2.solvePnP(obj, img, K, None, flags=cv2.SOLVEPNP_SQPNP)
        except cv2.error:
            return None
        if not ok:
            return None
        R, _ = cv2.Rodrigues(rvec)
        cam = (R @ obj.T).T + tvec.reshape(1, 3)
        return {name: tuple(float(v) for v in cam[TIPS[name]]) for name in TIPS}

    def _height(self, p3):
        """Height of a camera-space point above the calibrated desk plane, in units of the
        calibrated hover height (0 = on the desk, 1 = where you hovered while calibrating)."""
        plane = self.cfg["touch_plane"]
        if not plane or p3 is None:
            return None
        c, n, h = plane["c"], plane["n"], max(plane["h"], 0.006)
        return ((p3[0] - c[0]) * n[0] + (p3[1] - c[1]) * n[1] + (p3[2] - c[2]) * n[2]) / h

    def _palm_depth(self, hand):
        """How far each fingertip sits below the palm plane, in palm sizes (3D, view independent)."""
        W = hand.world or [(x * self.aspect, y, z * self.aspect) for x, y, z in hand.pts]
        p0, p5, p9, p17 = W[0], W[5], W[9], W[17]
        a = (p5[0] - p0[0], p5[1] - p0[1], p5[2] - p0[2])
        b = (p17[0] - p0[0], p17[1] - p0[1], p17[2] - p0[2])
        n = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1e-6
        n = (n[0] / ln, n[1] / ln, n[2] / ln)
        size = math.dist(p0, p9) or 1e-6
        out = {}
        for name in TIPS:
            t, base = W[TIPS[name]], W[BASES[name]]
            out[name] = ((t[0] - base[0]) * n[0] + (t[1] - base[1]) * n[1] + (t[2] - base[2]) * n[2]) / size
        return out

    def _key_down(self, el, k, u, v, now, st, score):
        spec = el.layout.keys[k].spec
        token = None
        send = self.out is not None and self.cfg["send_keys"]
        if spec.startswith("mouse_"):
            if send:     # held while touching, so you can drag things
                token = self.out.mouse_down("right" if spec == "mouse_right" else "left")
        elif spec == "caps":
            self.caps = not self.caps
        elif spec in MODIFIERS:
            self.held_mods.add(spec)
            if send:
                token = self.out.down(spec, self.caps, self.held_mods)
        elif send:
            token = self.out.down(spec, self.caps, self.held_mods)
        self.last_press = (now, el.id, k, self._conf(el, k, u, v, score), self._alts(el, k, u, v))
        self.recent.append((now, el.id, k, self.last_press[3]))
        st.events.append((el.id, k))
        if self.on_press:
            self.on_press()
        return token

    def _key_up(self, el, k, token):
        spec = el.layout.keys[k].spec
        if spec in MODIFIERS:
            self.held_mods.discard(spec)
        if self.out is not None:
            self.out.up(token)

    def release_all(self):
        """Lift every held key (when switching pages, turning the mode off, etc.)."""
        for cs in self.contacts.values():
            if cs.on and cs.key is not None:
                self._key_up(cs.key[0], cs.key[1], cs.token)
            cs.on, cs.key, cs.token, cs.pad = False, None, None, None
        self.held_mods.clear()

    def _contact(self, hk, hand, pts, depth, now, st, typing, tips3d=None):
        cal = self.cfg["touch_cal"]
        sens = self.cfg["touch_sens"]
        on_thr = 0.62 - 0.30 * (sens - 0.5)      # 0 = hovering, 1 = touching (from calibration)
        off_thr = on_thr - 0.22
        for name in TIPS:
            c = cal.get("%s:%s" % (hand.label, name)) or cal.get("*:%s" % name)
            if not c:
                continue
            hover, touch = c
            span = touch - hover
            if abs(span) < 1e-4:
                continue
            x = (depth[name] - hover) / span
            cs = self.contacts.setdefault((hk, name), _Contact())
            cs.ema = x if cs.ema is None else cs.ema * 0.45 + x * 0.55
            tip = pts[TIPS[name]]
            # height gate: the fingertip must actually be down at the desk, not curled in the air
            hgt = self._height(tips3d.get(name)) if tips3d else None
            if hgt is not None:
                prev = self.heights.get((hk, name))
                hgt = hgt if prev is None else prev * 0.5 + hgt * 0.5
                self.heights[(hk, name)] = hgt
            if hgt is not None:
                # desk height is the main signal (works for a straight pointing finger too);
                # finger bend only helps right at the edge
                on_h = 0.35 + 0.4 * (sens - 0.5)          # in hover heights: 0 = desk, 1 = hover
                off_h = on_h + 0.3
                start = hgt < on_h or (cs.ema > on_thr and hgt < on_h + 0.12)
                stop = hgt > off_h or (hgt > on_h and cs.ema < off_thr)
                close = max(0.0, min(1.0, 1.0 - (hgt - on_h) / (1.0 - on_h + 1e-6)))
            else:                                         # no desk plane: finger bend only
                start, stop = cs.ema > on_thr, cs.ema < off_thr
                close = max(0.0, min(1.0, cs.ema / max(on_thr, 1e-6)))
            if name != "thumb":
                st.meters.append((tip[0], tip[1], 1.0 if cs.on else close))
            if not cs.on and start and typing:
                cs.on, cs.t, cs.moved = True, now, 0.0
                el, k, u, v = self._hit(tip[0], tip[1])
                if el is not None and el.kind == "trackpad" and k is None and name == "index":
                    u, v = self._smooth_pad(hk, u, v, now, reset=True)
                    cs.pad = (el.id, u, v)
                elif el is not None and k is not None:
                    spec = el.layout.keys[k].spec
                    if name != "thumb" or spec == "space":
                        cs.key = (el, k)
                        cs.token = self._key_down(el, k, u, v, now, st, hand.score)
            elif cs.on and (stop or not typing):
                if cs.key is not None:
                    self._key_up(cs.key[0], cs.key[1], cs.token)
                if cs.pad is not None and now - cs.t < 0.25 and cs.moved < 0.35:
                    if self.out is not None and self.cfg["send_keys"]:
                        self.out.click()          # quick tap on the trackpad = click
                    if self.on_press:
                        self.on_press()
                cs.on, cs.key, cs.token, cs.pad = False, None, None, None
            if cs.on:
                st.contacts.append((tip[0], tip[1]))
                if cs.key is not None:
                    st.hover.setdefault(cs.key[0].id, {})[cs.key[1]] = 1.0
                if cs.pad is not None:   # real trackpad: only moves while touching
                    el, _, u, v = self._hit(tip[0], tip[1])
                    if el is not None and el.id == cs.pad[0]:
                        u, v = self._smooth_pad(hk, u, v, now)
                        du, dv = u - cs.pad[1], v - cs.pad[2]
                        cs.moved += math.hypot(du, dv)
                        cs.pad = (el.id, u, v)
                        du, dv = (-du if el.invert_x else du), (-dv if el.invert_y else dv)
                        if self.out is not None and self.cfg["send_keys"]:
                            lay = el.layout
                            speed = self.cfg["trackpad_speed"] * 1.3
                            self.pad_acc[0] += du / lay.w * self.screen[0] * speed
                            self.pad_acc[1] += dv / lay.h * self.screen[1] * speed
                            dx, dy = int(self.pad_acc[0]), int(self.pad_acc[1])
                            self.pad_acc[0] -= dx
                            self.pad_acc[1] -= dy
                            self.out.move(dx, dy)

    def _press(self, el, k, u, v, now, state, score=1.0):
        key = el.layout.keys[k]
        spec = key.spec
        if spec.startswith("mouse_"):
            if self.out is not None and self.cfg["send_keys"]:
                self.out.click("right" if spec == "mouse_right" else "left")
        elif spec in MODIFIERS:
            self.latched ^= {spec}
        elif spec == "caps":
            self.caps = not self.caps
        else:
            if self.out is not None and self.cfg["send_keys"]:
                self.out.key(spec, sorted(self.latched), self.caps)
            self.latched.clear()
        conf = self._conf(el, k, u, v, score)
        self.last_press = (now, el.id, k, conf, self._alts(el, k, u, v))
        self.recent.append((now, el.id, k, conf))
        state.events.append((el.id, k))
        if self.on_press:
            self.on_press()

    # ------------------------------------------------------------ main
    def update(self, hands, now, typing_enabled=True):
        st = State()
        mode = self.cfg["press_mode"]
        live_hands = set()
        best_hover = None   # (score, eid, k, u, v, progress, el)

        for hi, hand in enumerate(hands):
            hk = "%s%d" % (hand.label, hi)
            live_hands.add(hk)
            pts = hand.pts
            scale = self._scale(pts)
            depth = self._palm_depth(hand)
            for name, dval in depth.items():
                self.last_d[(hand.label, name)] = dval
            tips3d = self._tips_3d(hand) if self.cfg["better_tracking"] else None
            if tips3d:
                for name, p3 in tips3d.items():
                    self.last_tip3d[(hand.label, name)] = p3
            contact = self.contact_ready()
            # normal pressing (hover / tap / pinch over a key's area). With better tracking and
            # "only press on touch", ONLY a real touch on the desk presses keys.
            legacy = not (self.cfg["better_tracking"] and self.cfg["touch_only"]) and not contact
            ix, iy, _ = pts[8]
            ih = self.idx_hist.setdefault(hk, deque(maxlen=20))
            ih.append((now, ix, iy))

            # ---- hover info for the index finger (always shown)
            el, k, u, v = self._hit(ix, iy)
            prog = 0.0
            if el is not None and k is not None:
                if mode == "hover" and typing_enabled and legacy:
                    d = self.dwell.get(hk)
                    if d is None or d[0] != el.id or d[1] != k:
                        d = [el.id, k, now]
                        self.dwell[hk] = d
                    hold = self.cfg["hover_ms"] / 1000.0
                    prog = (now - d[2]) / hold
                    if prog >= 1.0:
                        self._press(el, k, u, v, now, st, hand.score)
                        d[2] = now + self.cfg["repeat_ms"] / 1000.0 - hold  # hold to repeat
                        prog = 1.0
                    prog = max(0.0, min(1.0, prog))
                st.hover.setdefault(el.id, {})[k] = max(0.35, prog)
                c = self._conf(el, k, u, v, hand.score)
                if best_hover is None or c + prog > best_hover[0]:
                    best_hover = (c + prog, el, k, u, v, prog, c)
            else:
                self.dwell.pop(hk, None)
            st.pointers.append((ix, iy, prog))

            # ---- pinch
            d_pinch = math.hypot((pts[4][0] - ix) * self.aspect, pts[4][1] - iy) / scale
            was = self.pinch.get(hk, False)
            pinched = d_pinch < (0.42 if was else 0.28)
            self.pinch[hk] = pinched
            onset = pinched and not was
            if onset and typing_enabled and legacy:
                # use where the index finger was just before the pinch started
                past = [h for h in ih if now - h[0] >= 0.12]
                px, py = (past[-1][1], past[-1][2]) if past else (ix, iy)
                pel, pk, pu, pv = self._hit(px, py)
                if pel is not None:
                    if pel.kind == "trackpad" and pk is None:
                        if self.out is not None and self.cfg["send_keys"]:
                            self.out.click()
                        if self.on_press:
                            self.on_press()
                    elif pk is not None and (mode == "pinch" or pel.kind == "trackpad"):
                        self._press(pel, pk, pu, pv, now, st, hand.score)

            if contact:
                # ---- better tracking: real touches
                self._contact(hk, hand, pts, depth, now, st, typing_enabled, tips3d)
            if legacy:
                # ---- taps
                if mode == "tap" and typing_enabled:
                    self._taps(hk, hand, pts, scale, now, st)
                # ---- trackpad
                if typing_enabled:
                    self._trackpad(hk, pts, now)

        # forget hands that vanished
        for store in (self.dwell, self.pinch, self.idx_hist, self.pad_prev, self.pad_filters):
            for hk in list(store):
                if hk not in live_hands:
                    store.pop(hk, None)
        for fk in list(self.fingers):
            if fk[0] not in live_hands:
                self.fingers.pop(fk)
        for ck in list(self.contacts):
            if ck[0] not in live_hands:
                cs = self.contacts.pop(ck)
                if cs.on and cs.key is not None:
                    self._key_up(cs.key[0], cs.key[1], cs.token)

        # ---- what the right panel shows
        combo = self._combo(now)
        if combo:
            keys, conf = combo
            t, eid, k, _, alts = self.last_press
            st.label = " + ".join(_big_label(key) for _, _, key in keys)
            st.keys = [(eid2, k2) for eid2, k2, _ in keys]
            st.confidence = conf
            st.alternatives = alts if len(keys) == 1 else []
            st.progress = 1.0 if self._held_keys() else max(0.0, 1.0 - (now - t) / 0.6)
            st.focus = st.keys[-1]
            st.pressed = True
        elif best_hover is not None:
            _, el, k, u, v, prog, c = best_hover
            st.label = _big_label(el.layout.keys[k])
            st.confidence = c
            st.alternatives = self._alts(el, k, u, v)
            st.progress = prog
            st.focus = (el.id, k)
        return st

    def _smooth_pad(self, hk, u, v, now, reset=False):
        """Trackpad position after smoothing (setting 0 = raw, 1 = very smooth)."""
        sm = self.cfg["trackpad_smoothing"]
        if sm <= 0.01:
            return u, v
        f = self.pad_filters.get(hk)
        if f is None or reset:
            min_cut = 4.0 * (1.0 - sm) ** 2 + 0.25      # Hz: lower = smoother when moving slowly
            f = self.pad_filters[hk] = (OneEuro(min_cut, 0.5), OneEuro(min_cut, 0.5))
        return f[0](u, now), f[1](v, now)

    def _held_keys(self):
        return [cs.key for cs in self.contacts.values() if cs.on and cs.key is not None]

    def _combo(self, now):
        """Keys to show together: everything held down (better tracking) plus keys pressed
        within a quarter second of the latest press. Modifiers first, like 'Shift + A'."""
        by_id = {e.id: e for e in self.elements}
        out, seen, confs = [], set(), []
        for el, k in self._held_keys():
            if (el.id, k) not in seen:
                seen.add((el.id, k))
                out.append((el.id, k, el.layout.keys[k]))
        if self.last_press and now - self.last_press[0] < 1.2:
            latest = self.last_press[0]
            for t, eid, k, conf in self.recent:
                el = by_id.get(eid)
                if el is None or latest - t > 0.25 or (eid, k) in seen:
                    continue
                seen.add((eid, k))
                out.append((eid, k, el.layout.keys[k]))
                confs.append(conf)
        if not out:
            return None
        order = {"ctrl": 0, "shift": 1, "alt": 2, "win": 3}
        out.sort(key=lambda item: order.get(item[2].spec, 9))
        conf = min(confs) if confs else (self.last_press[3] if self.last_press else 1.0)
        return out, conf

    def _taps(self, hk, hand, pts, scale, now, st):
        sens = self.cfg["tap_sens"]
        thr = 4.0 + (1.2 - 4.0) * sens          # hand-lengths per second
        axis = self.cfg["tap_axis"]
        names = ("index", "middle", "ring", "pinky", "thumb")
        for name in names:
            tip, base = pts[TIPS[name]], pts[BASES[name]]
            if axis == "depth":
                sig = (tip[2] - base[2]) * self.aspect / scale
            else:
                sig = (tip[1] - base[1]) / scale
            f = self.fingers.setdefault((hk, name), _Finger())
            f.hist.append((now, sig, tip[0], tip[1]))
            ref = None
            for h in f.hist:
                if now - h[0] <= 0.09:
                    ref = h
                    break
            if ref is None or now - ref[0] < 0.02:
                continue
            vel = (sig - ref[1]) / (now - ref[0])
            if f.state == "idle":
                if vel > thr:
                    f.state, f.t, f.peak = "falling", now, vel
            elif f.state == "falling":
                f.peak = max(f.peak, vel)
                if vel < thr * 0.3 or now - f.t > 0.25:
                    f.state, f.t = "down", now
                    # fingers next to a tapping finger move along a bit: ignore a press that is
                    # much weaker than another finger's at the same moment (two real taps both fire)
                    strongest = max((g.peak for (h2, n2), g in self.fingers.items()
                                     if h2 == hk and g.state in ("falling", "down") and now - g.t < 0.12),
                                    default=f.peak)
                    if f.peak >= strongest * 0.55:
                        el, k, u, v = self._hit(tip[0], tip[1])
                        if el is not None and k is not None:
                            spec = el.layout.keys[k].spec
                            if name != "thumb" or spec == "space":   # thumbs only press space (pinching moves the thumb)
                                self._press(el, k, u, v, now, st, hand.score)
                        elif el is not None and el.kind == "trackpad" and name == "index":
                            if self.out is not None and self.cfg["send_keys"]:
                                self.out.click()
            elif f.state == "down":
                if vel < -thr * 0.4 or now - f.t > 0.35:
                    f.state = "idle"

    def _trackpad(self, hk, pts, now):
        ix, iy, _ = pts[8]
        el, k, u, v = self._hit(ix, iy)
        if el is None or el.kind != "trackpad" or k is not None:   # off the pad, or on a button
            self.pad_prev.pop(hk, None)
            return
        mx, my, _ = pts[12]
        el2, _, u2, v2 = self._hit(mx, my)
        two = el2 is el and math.hypot(u2 - u, v2 - v) < 1.2
        mode = "scroll" if two else "move"
        prev = self.pad_prev.get(hk)
        fresh = prev is None or prev[0] != el.id or prev[3] != mode
        u, v = self._smooth_pad(hk, u, v, now, reset=fresh)
        self.pad_prev[hk] = (el.id, u, v, mode)
        if fresh:
            return
        du, dv = u - prev[1], v - prev[2]
        du, dv = (-du if el.invert_x else du), (-dv if el.invert_y else dv)
        if self.out is None or not self.cfg["send_keys"]:
            return
        lay = el.layout
        speed = self.cfg["trackpad_speed"] * 1.3
        if mode == "move":
            self.pad_acc[0] += du / lay.w * self.screen[0] * speed
            self.pad_acc[1] += dv / lay.h * self.screen[1] * speed
            dx, dy = int(self.pad_acc[0]), int(self.pad_acc[1])
            self.pad_acc[0] -= dx
            self.pad_acc[1] -= dy
            self.out.move(dx, dy)
        else:
            self.pad_acc[2] += -dv * 4.0
            s = int(self.pad_acc[2])
            self.pad_acc[2] -= s
            self.out.scroll(s)


def _big_label(key):
    if len(key.spec) == 1:
        return key.spec.upper()
    return {"space": "Space", "backspace": "⌫", "enter": "⏎", "caps": "Caps", "shift": "Shift", "ctrl": "Ctrl",
            "alt": "Alt", "win": "Win", "esc": "Esc", "menu": "☰", "left": "←", "right": "→", "up": "↑",
            "down": "↓", "numlock": "Num", "mouse_left": "Left click",
            "mouse_right": "Right click"}.get(key.spec, key.label)
