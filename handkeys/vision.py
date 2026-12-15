"""Camera capture + MediaPipe hand tracking on a background thread."""
import os
import sys
import time
import urllib.request

import cv2
import numpy as np
from PySide6.QtCore import QMutex, QThread, Signal
from PySide6.QtGui import QImage

from .theme import MODELS_DIR

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/latest/hand_landmarker.task")
MODEL_PATH = os.path.join(MODELS_DIR, "hand_landmarker.task")

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]


_camera_cache = None


def list_cameras(refresh=False):
    """[(index, name)] of connected cameras. Names come from DirectShow on Windows."""
    global _camera_cache
    if _camera_cache is not None and not refresh:
        return _camera_cache
    cams = []
    try:
        from cv2_enumerate_cameras import enumerate_cameras
        backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        seen = {}
        for info in enumerate_cameras(backend):
            idx = info.index if sys.platform == "win32" else info.index - info.backend
            name = info.name or "Camera %d" % (idx + 1)
            seen[name] = seen.get(name, 0) + 1
            if seen[name] > 1:
                name = "%s (%d)" % (name, seen[name])
            if all(i != idx for i, _ in cams):
                cams.append((idx, name))
    except Exception:
        cams = []
    if not cams:   # library missing or no names: offer the usual first few
        cams = [(i, "Camera %d" % (i + 1)) for i in range(4)]
    _camera_cache = cams
    return cams


class Hand:
    __slots__ = ("label", "pts", "score", "world")

    def __init__(self, label, pts, score, world=None):
        self.label = label      # "Left" / "Right"
        self.pts = pts          # 21 x (x, y, z), x/y normalized to the displayed image
        self.score = score
        self.world = world      # 21 x (x, y, z) in metres around the hand (3D shape), or None


class SurfaceTracker:
    """Follows the desk surface: tracks corner features with optical flow (ignoring hands)
    and estimates a homography from the anchor frame to the current frame."""

    WIDTH = 320   # tracking resolution, cheap but plenty for a flat surface

    def __init__(self):
        self.reset()

    def reset(self):
        self.base = np.eye(3)        # anchor -> frame where the current features were seeded
        self.H = np.eye(3)           # anchor -> current frame (pixels of the small image)
        self.prev = None
        self.ref_pts = self.cur_pts = None
        self.smooth = None

    def _mask(self, shape, hand_boxes, focus):
        h, w = shape
        mask = np.zeros((h, w), np.uint8)
        if focus:
            for x0, y0, x1, y1 in focus:   # area around the elements = the surface we care about
                pw, ph = (x1 - x0) * 0.45, (y1 - y0) * 0.6
                cv2.rectangle(mask, (int((x0 - pw) * w), int((y0 - ph) * h)),
                              (int((x1 + pw) * w), int((y1 + ph) * h)), 255, -1)
        else:
            mask[:] = 255
        for x0, y0, x1, y1 in hand_boxes:
            cv2.rectangle(mask, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), 0, -1)
        return mask

    def _seed(self, gray, hand_boxes, focus):
        pts = cv2.goodFeaturesToTrack(gray, 220, 0.01, 7, mask=self._mask(gray.shape, hand_boxes, focus))
        if pts is None or len(pts) < 25:
            pts = cv2.goodFeaturesToTrack(gray, 220, 0.01, 7, mask=self._mask(gray.shape, hand_boxes, None))
        self.base = self.H.copy()
        self.ref_pts = pts
        self.cur_pts = None if pts is None else pts.copy()

    @staticmethod
    def _in_boxes(pts, boxes, w, h):
        inside = np.zeros(len(pts), bool)
        for x0, y0, x1, y1 in boxes:
            inside |= ((pts[:, 0] >= x0 * w) & (pts[:, 0] <= x1 * w) & (pts[:, 1] >= y0 * h) & (pts[:, 1] <= y1 * h))
        return inside

    def update(self, frame_bgr, hand_boxes, focus):
        fh, fw = frame_bgr.shape[:2]
        sw, sh = self.WIDTH, int(round(self.WIDTH * fh / fw))
        gray = cv2.cvtColor(cv2.resize(frame_bgr, (sw, sh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        if self.prev is None or self.cur_pts is None or len(self.cur_pts) < 20:
            self._seed(gray, hand_boxes, focus)
            self.prev = gray
            return self._normalized(sw, sh)
        lk = dict(winSize=(21, 21), maxLevel=3,
                  criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03))
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(self.prev, gray, self.cur_pts, None, **lk)
        back, st2, _ = cv2.calcOpticalFlowPyrLK(gray, self.prev, nxt, None, **lk)
        fb = np.linalg.norm((back - self.cur_pts).reshape(-1, 2), axis=1)
        good = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < 1.0)
        good &= ~self._in_boxes(nxt.reshape(-1, 2), hand_boxes, sw, sh)   # fingers aren't the floor
        self.ref_pts, self.cur_pts = self.ref_pts[good], nxt[good]
        if len(self.cur_pts) >= 12:
            Hrel, inl = cv2.findHomography(self.ref_pts, self.cur_pts, cv2.RANSAC, 2.5)
            if Hrel is not None and inl is not None and int(inl.sum()) >= 10:
                cand = Hrel @ self.base
                if self._sane(cand, sw, sh):
                    self.H = cand / cand[2, 2]
                keep = inl.ravel() == 1
                self.ref_pts, self.cur_pts = self.ref_pts[keep], self.cur_pts[keep]
        self.prev = gray
        if len(self.cur_pts) < 45:          # running out of features: re-seed from here
            self._seed(gray, hand_boxes, focus)
        return self._normalized(sw, sh)

    @staticmethod
    def _sane(H, w, h):
        a = H[:2, :2]
        det = float(np.linalg.det(a))
        if not (0.25 < det < 4.0):
            return False
        c = np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)
        m = cv2.perspectiveTransform(c, H).reshape(-1, 2)
        return bool(np.all(np.abs(m - c.reshape(-1, 2)) < max(w, h) * 1.5))

    def _normalized(self, w, h):
        # smooth the mapped image corners (kills sub-pixel jitter, keeps real motion)
        c = np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)
        m = cv2.perspectiveTransform(c, self.H).reshape(-1, 2)
        if self.smooth is None:
            self.smooth = m
        else:
            d = float(np.max(np.linalg.norm(m - self.smooth, axis=1)))
            a = 0.0 if d < 0.25 else min(1.0, 0.35 + d * 0.15)   # deadband, faster when moving a lot
            self.smooth = self.smooth + (m - self.smooth) * a
        Hs = cv2.getPerspectiveTransform(c.reshape(-1, 2), self.smooth.astype(np.float32))
        S = np.diag([w, h, 1.0])
        N = np.linalg.inv(S) @ Hs @ S
        N /= N[2, 2]
        return tuple(float(v) for v in N.ravel())


def ensure_model(status=None):
    if os.path.exists(MODEL_PATH) and os.path.getsize(MODEL_PATH) > 1_000_000:
        return MODEL_PATH
    os.makedirs(MODELS_DIR, exist_ok=True)
    if status:
        status("Downloading hand model (first run only)…")
    tmp = MODEL_PATH + ".part"
    urllib.request.urlretrieve(MODEL_URL, tmp)
    os.replace(tmp, MODEL_PATH)
    return MODEL_PATH


class VisionThread(QThread):
    frame_ready = Signal(QImage, list, float, object, int)   # image, hands, fps, surface H (9 floats), epoch
    camera_info = Signal(int, int)              # actual camera resolution
    status = Signal(str)

    def __init__(self, source=0, resolution=(1280, 720), max_hands=2, det_conf=0.6, mirror=True):
        super().__init__()
        self.source = source            # device index (int) or stream URL (str)
        self.req_res = resolution
        self.max_hands = max_hands
        self.det_conf = det_conf
        self.mirror = mirror
        self._display = (640, 480)
        self._lock = QMutex()
        self._running = True
        self.anchor = True
        self.tracker = SurfaceTracker()
        self._focus = []
        self._epoch = 0
        self._reset_req = False

    def reset_anchor(self, epoch):
        """Start following the surface again from the current frame (identity)."""
        self._lock.lock()
        self._epoch = epoch
        self._reset_req = True
        self._lock.unlock()

    def set_focus(self, rects):
        self._lock.lock()
        self._focus = list(rects)
        self._lock.unlock()

    def set_display_size(self, w, h):
        self._lock.lock()
        self._display = (max(16, int(w)), max(16, int(h)))
        self._lock.unlock()

    def stop(self):
        self._running = False
        self.wait(3000)

    # ------------------------------------------------------------------
    def _open_camera(self):
        if isinstance(self.source, str):   # phone / network camera
            cap = cv2.VideoCapture(self.source)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ok, frame = cap.read()
                if ok and frame is not None:
                    return cap, frame
            cap.release()
            return None, None
        backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF] if sys.platform == "win32" else [cv2.CAP_ANY]
        for be in backends:
            cap = cv2.VideoCapture(int(self.source), be)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.req_res[0])
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.req_res[1])
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ok, frame = cap.read()
                if ok and frame is not None:
                    return cap, frame
            cap.release()
        return None, None

    def _make_landmarker(self):
        try:
            path = ensure_model(self.status.emit)
        except Exception as e:  # no internet etc.
            self.status.emit("Couldn't download the hand model: %s" % e)
            return None
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
        opts = vision.HandLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=path),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=self.max_hands,
            min_hand_detection_confidence=self.det_conf,
            min_hand_presence_confidence=self.det_conf,
            min_tracking_confidence=0.5,
        )
        return vision.HandLandmarker.create_from_options(opts)

    def run(self):
        if isinstance(self.source, str):
            if not self.source.strip():
                self.status.emit("Type your camera's URL in Settings → Camera")
                return
            self.status.emit("Connecting to camera stream…")
        else:
            self.status.emit("Starting camera…")
        cap, frame = self._open_camera()
        if cap is None:
            self.status.emit("Couldn't open the camera stream (check the URL)" if isinstance(self.source, str)
                             else "No camera found (check Settings → Camera)")
            return
        h, w = frame.shape[:2]
        self.camera_info.emit(w, h)

        landmarker = self._make_landmarker()
        import mediapipe as mp
        self.status.emit("")

        t0 = time.perf_counter()
        last_ts = -1
        fps, last = 0.0, time.perf_counter()
        while self._running:
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.01)
                continue
            if self.mirror:
                frame = cv2.flip(frame, 1)
            fh, fw = frame.shape[:2]

            hands = []
            if landmarker is not None:
                # detect on a smaller copy: much faster, landmarks are normalized anyway
                scale = 640.0 / fw if fw > 640 else 1.0
                small = cv2.resize(frame, (int(fw * scale), int(fh * scale)), interpolation=cv2.INTER_AREA) \
                    if scale < 1.0 else frame
                rgb_small = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                ts = int((time.perf_counter() - t0) * 1000)
                if ts <= last_ts:
                    ts = last_ts + 1
                last_ts = ts
                try:
                    res = landmarker.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_small), ts)
                    for i, lms in enumerate(res.hand_landmarks):
                        label, score = "Right", 1.0
                        if res.handedness and i < len(res.handedness) and res.handedness[i]:
                            label = res.handedness[i][0].category_name
                            score = res.handedness[i][0].score
                        world = None
                        wl = getattr(res, "hand_world_landmarks", None)
                        if wl and i < len(wl):
                            world = [(w.x, w.y, w.z) for w in wl[i]]
                        hands.append(Hand(label, [(lm.x, lm.y, lm.z) for lm in lms], score, world))
                except Exception as e:
                    self.status.emit("Tracking error: %s" % e)

            self._lock.lock()
            dw, dh = self._display
            focus, epoch, reset = self._focus, self._epoch, self._reset_req
            self._reset_req = False
            self._lock.unlock()

            surface = None
            if self.anchor:
                if reset:
                    self.tracker.reset()
                boxes = []
                for hd in hands:
                    xs = [p[0] for p in hd.pts]
                    ys = [p[1] for p in hd.pts]
                    pw, ph = (max(xs) - min(xs)) * 0.3 + 0.02, (max(ys) - min(ys)) * 0.3 + 0.02
                    boxes.append((min(xs) - pw, min(ys) - ph, max(xs) + pw, max(ys) + ph))
                try:
                    surface = self.tracker.update(frame, boxes, focus)
                except cv2.error:
                    surface = None
            elif reset:
                self.tracker.reset()
            disp = cv2.resize(frame, (dw, dh), interpolation=cv2.INTER_AREA if dw < fw else cv2.INTER_LINEAR)
            disp = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)
            img = QImage(disp.data, dw, dh, dw * 3, QImage.Format_RGB888).copy()

            now = time.perf_counter()
            dt = now - last
            last = now
            if dt > 0:
                fps = fps * 0.9 + (1.0 / dt) * 0.1 if fps else 1.0 / dt
            self.frame_ready.emit(img, hands, fps, surface, epoch)

        cap.release()
        if landmarker is not None:
            landmarker.close()
