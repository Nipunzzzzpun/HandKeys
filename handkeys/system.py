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


class Sound:
    """Key click using Windows' built-in player (no extra libraries).

    .wav only. Volume is applied by writing a quieter copy of the file to the temp folder.
    """

    def __init__(self, parent=None):
        self.file = None
        self.volume = None
        self.path = None

    def load(self, filename, volume):
        if filename == self.file and volume == self.volume:
            return
        self.file, self.volume = filename, volume
        self.path = None
        src = os.path.join(SOUNDS_DIR, filename)
        if not os.path.exists(src):
            return
        if volume >= 0.999:
            self.path = src
            return
        try:
            import tempfile
            import wave

            import numpy as np
            with wave.open(src, "rb") as w:
                params = w.getparams()
                data = w.readframes(params.nframes)
            if params.sampwidth != 2:          # only 16-bit can be scaled; play others as-is
                self.path = src
                return
            samples = (np.frombuffer(data, np.int16) * max(0.0, volume)).astype(np.int16)
            out = os.path.join(tempfile.gettempdir(), "handkeys_click.wav")
            with wave.open(out, "wb") as w:
                w.setparams(params)
                w.writeframes(samples.tobytes())
            self.path = out
        except Exception:
            self.path = src

    def play(self):
        if not self.path or self.volume is not None and self.volume <= 0.001:
            return
        if IS_WIN:
            import winsound
            winsound.PlaySound(self.path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
