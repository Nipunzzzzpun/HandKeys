"""Turns hand landmarks into key presses / mouse movement.

Press modes
  hover : hold your index fingertip on a key until the bar fills
  tap   : tap a finger down (fast dip of the fingertip relative to its knuckle)
  pinch : point with the index finger, pinch thumb + index to press
The trackpad element moves the mouse with the index finger, pinch (or tap) clicks,
index + middle finger together scrolls.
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

    def move(self, dx, dy):
        if self.mouse is not None and (dx or dy):
            self.mouse.move(int(round(dx)), int(round(dy)))

    def click(self):
        if self.mouse is not None:
            self.mouse.click(self._B.left)

    def scroll(self, dy):
        if self.mouse is not None and dy:
            self.mouse.scroll(0, dy)


class _Finger:
    __slots__ = ("hist", "state", "t", "pos")

    def __init__(self):
        self.hist = deque(maxlen=12)   # (t, signal, nx, ny)
        self.state = "idle"
        self.t = 0.0
        self.pos = None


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
        self.block = {}          # hand -> time until which other fingers can't fire
        self.last_press = None   # (t, eid, key, conf, alts)

    # ------------------------------------------------------------ helpers
    def _hit(self, nx, ny):
        """Topmost element + key under a normalized point."""
        for el in reversed(self.elements):
            uv = el.locate(nx, ny)
            if uv is None:
                continue
            u, v = uv
            if el.kind == "trackpad":
                return el, None, u, v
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

    def _press(self, el, k, u, v, now, state, score=1.0):
        key = el.layout.keys[k]
        spec = key.spec
        if spec in MODIFIERS:
            self.latched ^= {spec}
        elif spec == "caps":
            self.caps = not self.caps
        else:
            if self.out is not None and self.cfg["send_keys"]:
                self.out.key(spec, sorted(self.latched), self.caps)
            self.latched.clear()
        conf = self._conf(el, k, u, v, score)
        self.last_press = (now, el.id, k, conf, self._alts(el, k, u, v))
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
            ix, iy, _ = pts[8]
            ih = self.idx_hist.setdefault(hk, deque(maxlen=20))
            ih.append((now, ix, iy))

            # ---- hover info for the index finger (always shown)
            el, k, u, v = self._hit(ix, iy)
            prog = 0.0
            if el is not None and k is not None:
                if mode == "hover" and typing_enabled:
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
            if onset and typing_enabled:
                # use where the index finger was just before the pinch started
                past = [h for h in ih if now - h[0] >= 0.12]
                px, py = (past[-1][1], past[-1][2]) if past else (ix, iy)
                pel, pk, pu, pv = self._hit(px, py)
                if pel is not None:
                    if pel.kind == "trackpad":
                        if self.out is not None and self.cfg["send_keys"]:
                            self.out.click()
                        if self.on_press:
                            self.on_press()
                    elif mode == "pinch" and pk is not None:
                        self._press(pel, pk, pu, pv, now, st, hand.score)

            # ---- taps
            if mode == "tap" and typing_enabled:
                self._taps(hk, hand, pts, scale, now, st)

            # ---- trackpad
            if typing_enabled:
                self._trackpad(hk, pts, now)

        # forget hands that vanished
        for store in (self.dwell, self.pinch, self.idx_hist, self.pad_prev):
            for hk in list(store):
                if hk not in live_hands:
                    store.pop(hk, None)
        for fk in list(self.fingers):
            if fk[0] not in live_hands:
                self.fingers.pop(fk)

        # ---- what the right panel shows
        if self.last_press and now - self.last_press[0] < 1.2:
            t, eid, k, conf, alts = self.last_press
            el = next((e for e in self.elements if e.id == eid), None)
            if el is not None:
                st.label = _big_label(el.layout.keys[k])
                st.confidence = conf
                st.alternatives = alts
                st.progress = max(0.0, 1.0 - (now - t) / 0.6)
                st.focus = (eid, k)
        elif best_hover is not None:
            _, el, k, u, v, prog, c = best_hover
            st.label = _big_label(el.layout.keys[k])
            st.confidence = c
            st.alternatives = self._alts(el, k, u, v)
            st.progress = prog
            st.focus = (el.id, k)
        return st

    def _taps(self, hk, hand, pts, scale, now, st):
        sens = self.cfg["tap_sens"]
        thr = 4.0 + (1.2 - 4.0) * sens          # hand-lengths per second
        axis = self.cfg["tap_axis"]
        block_until = self.block.get(hk, 0.0)
        for name in ("index", "middle", "ring", "pinky", "thumb"):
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
                    f.state, f.t = "falling", now
            elif f.state == "falling":
                if vel < thr * 0.3 or now - f.t > 0.25:
                    f.state, f.t = "down", now
                    if now >= block_until:
                        el, k, u, v = self._hit(tip[0], tip[1])
                        if el is not None and k is not None and el.kind != "trackpad":
                            spec = el.layout.keys[k].spec
                            if name != "thumb" or spec == "space":
                                self._press(el, k, u, v, now, st, hand.score)
                                self.block[hk] = now + 0.12
                                block_until = self.block[hk]
                        elif el is not None and el.kind == "trackpad" and name == "index":
                            if self.out is not None and self.cfg["send_keys"]:
                                self.out.click()
            elif f.state == "down":
                if vel < -thr * 0.4 or now - f.t > 0.35:
                    f.state = "idle"

    def _trackpad(self, hk, pts, now):
        ix, iy, _ = pts[8]
        el, _, u, v = self._hit(ix, iy)
        if el is None or el.kind != "trackpad":
            self.pad_prev.pop(hk, None)
            return
        mx, my, _ = pts[12]
        el2, _, u2, v2 = self._hit(mx, my)
        two = el2 is el and math.hypot(u2 - u, v2 - v) < 1.2
        mode = "scroll" if two else "move"
        prev = self.pad_prev.get(hk)
        self.pad_prev[hk] = (el.id, u, v, mode)
        if prev is None or prev[0] != el.id or prev[3] != mode:
            return
        du, dv = u - prev[1], v - prev[2]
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
    return {"space": "space", "backspace": "⌫", "enter": "⏎", "caps": "caps"}.get(key.spec, key.label)
