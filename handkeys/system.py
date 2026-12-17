"""Windows-specific window tweaks and key-press sounds."""
import os
import sys


from .theme import SOUNDS_DIR

IS_WIN = sys.platform == "win32"

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _GetLong = getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW)
    _SetLong = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
    _GetLong.restype = ctypes.c_ssize_t
    _GetLong.argtypes = [wintypes.HWND, ctypes.c_int]
    _SetLong.restype = ctypes.c_ssize_t
    _SetLong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000


def set_no_activate(widget, on: bool):
    """Clicking the window won't take keyboard focus away from the app you're typing into."""
    if not IS_WIN:
        return
    hwnd = int(widget.winId())
    style = _GetLong(hwnd, GWL_EXSTYLE)
    new = (style | WS_EX_NOACTIVATE | WS_EX_APPWINDOW) if on else ((style & ~WS_EX_NOACTIVATE) | WS_EX_APPWINDOW)
    if new != style:
        _SetLong(hwnd, GWL_EXSTYLE, new)


def set_topmost(widget, on: bool):
    """Always on top. Uses Qt's own flag (so Qt keeps it when it updates the window) plus the
    Windows call to push it above everything right now."""
    from PySide6.QtCore import Qt
    if bool(widget.windowFlags() & Qt.WindowStaysOnTopHint) != on:
        geo = widget.geometry()
        visible = widget.isVisible()
        widget.setWindowFlag(Qt.WindowStaysOnTopHint, on)   # recreates the native window
        widget.setGeometry(geo)
        if visible:
            widget.show()
    reassert_topmost(widget, on)


def reassert_topmost(widget, on=True):
    """Cheap: re-push the window to the top of the z-order (other apps can knock it down)."""
    if not IS_WIN or not widget.isVisible():
        return
    hwnd = int(widget.winId())
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    flags = 0x0001 | 0x0002 | 0x0010  # NOSIZE | NOMOVE | NOACTIVATE
    _user32.SetWindowPos(hwnd, HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0, flags)


AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".wma")


def user_sounds_dir():
    """Sounds you add yourself live here (outside the project, so they don't go to GitHub)."""
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "HandKeys", "sounds")
    os.makedirs(d, exist_ok=True)
    return d


def find_sound(filename):
    for folder in (user_sounds_dir(), SOUNDS_DIR):
        path = os.path.join(folder, filename)
        if os.path.exists(path):
            return path
    return None


def list_sounds():
    names = []
    for folder in (SOUNDS_DIR, user_sounds_dir()):
        try:
            for f in sorted(os.listdir(folder)):
                if f.lower().endswith(AUDIO_EXTS) and f not in names:
                    names.append(f)
        except OSError:
            pass
    return names


class Sound:
    """Key click through Windows' built-in media player (MCI): plays .wav, .mp3, .wma and anything
    else Windows can decode, with volume control and no extra libraries. A few 'voices' so fast
    typing can overlap."""

    VOICES = 4

    def __init__(self, parent=None):
        self.path = None
        self.volume = 1.0
        self.aliases = []
        self._i = 0

    @staticmethod
    def _mci(cmd):
        if not IS_WIN:
            return 1
        buf = ctypes.create_unicode_buffer(256)
        return ctypes.windll.winmm.mciSendStringW(cmd, buf, 255, None)

    def _close(self):
        for a in self.aliases:
            self._mci("close %s" % a)
        self.aliases = []

    def load(self, filename, volume):
        path = find_sound(filename)
        if path != self.path:
            self._close()
            self.path = path
            if path and IS_WIN:
                for i in range(self.VOICES):
                    alias = "handkeys_snd%d" % i
                    self._mci("close %s" % alias)
                    if self._mci('open "%s" type mpegvideo alias %s' % (path, alias)) == 0:
                        self.aliases.append(alias)
        self.volume = max(0.0, min(1.0, volume))
        for a in self.aliases:
            self._mci("setaudio %s volume to %d" % (a, int(self.volume * 1000)))

    def play(self):
        if self.volume <= 0.001 or not self.path:
            return
        if self.aliases:
            a = self.aliases[self._i % len(self.aliases)]
            self._i += 1
            self._mci("play %s from 0" % a)
        elif IS_WIN and self.path.lower().endswith(".wav"):   # fallback: plain .wav player
            import winsound
            winsound.PlaySound(self.path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
