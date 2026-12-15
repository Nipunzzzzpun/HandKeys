"""Settings with defaults, saved as JSON in %APPDATA%/HandKeys."""
import copy
import json
import os

from PySide6.QtCore import QObject, QTimer, Signal

DEFAULTS = {
    # general
    "mirror": True,
    "startup_pos": False,
    "startup_x": 120,
    "startup_y": 120,
    "sound": False,
    "sound_file": "PlaceholderClick.wav",
    "volume": 1.0,
    # camera
    "camera_index": 0,          # device number, or "url" for a phone / network camera
    "camera_url": "",
    "resolution": "1280x720",
    "two_hands": True,
    "skeleton": True,
    "det_conf": 0.6,
    "show_camera": True,
    "anchor": True,             # elements follow the desk surface when the camera/desk moves
    # typing
    "press_mode": "tap",        # hover | tap | pinch
    "hover_ms": 650,
    "tap_sens": 0.5,
    "tap_axis": "vertical",     # vertical (camera in front) | depth (camera above)
    "repeat_ms": 900,
    "trackpad_speed": 1.0,
    "trackpad_smoothing": 0.5,  # 0 = raw, 1 = very smooth (One Euro filter)
    "better_tracking": False,   # detect real finger contact (needs calibration)
    "touch_only": True,         # with better tracking: only a real touch presses (no hover/tap/pinch)
    "touch_sens": 0.5,
    "touch_cal": {},            # "Right:index" -> [hover value, touch value]
    "touch_plane": None,        # desk plane from calibration: {"c": point, "n": normal, "h": hover height}
    # window / output
    "send_keys": True,
    "no_focus": True,
    "on_top": False,
    "camera_faces_me": True,
    "element_opacity": 0.9,
    "snap_angle": 15,           # degrees, used while holding Shift when rotating
    "anim_speed": 1.0,
    "splash": True,             # dramatic startup animation
    "window_size": 0.55,         # fraction of the largest size that fits the screen
    "show_reset_icons": True,   # little "reset to default" button next to changed settings
    # remembered state
    "last_cam_w": 1280,
    "last_cam_h": 720,
    "elements": None,
}

def _config_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "HandKeys")
    os.makedirs(d, exist_ok=True)
    return d


class Config(QObject):
    changed = Signal(str)

    def __init__(self, path=None):
        super().__init__()
        self.path = path or os.path.join(_config_dir(), "settings.json")
        self.data = copy.deepcopy(DEFAULTS)
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            for k, v in saved.items():
                if k in DEFAULTS:
                    self.data[k] = v
        except (OSError, ValueError):
            pass
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.save)

    def __getitem__(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def set(self, key, value, quiet=False):
        if self.data.get(key) == value:
            return
        self.data[key] = value
        self._timer.start()
        if not quiet:
            self.changed.emit(key)

    def reset(self, keys):
        for k in keys:
            self.set(k, copy.deepcopy(DEFAULTS[k]))

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            pass
