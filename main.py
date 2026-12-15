"""HandKeys - type and move the mouse with your hands, no keyboard needed."""
import faulthandler
import os
import sys
import threading
import traceback

# ---- crash log: errors (and hard crashes) go to logs/crash.log, since run.bat has no console
_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
os.makedirs(_LOG_DIR, exist_ok=True)
_log = open(os.path.join(_LOG_DIR, "crash.log"), "w", encoding="utf-8", buffering=1)
faulthandler.enable(_log)


def _excepthook(kind, value, tb):
    _log.write("".join(traceback.format_exception(kind, value, tb)) + "\n")
    sys.__excepthook__(kind, value, tb)


sys.excepthook = _excepthook
threading.excepthook = lambda a: _excepthook(a.exc_type, a.exc_value, a.exc_traceback)

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

from handkeys import theme
from handkeys.config import Config


def main():
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("HandKeys")
    app.setWindowIcon(QIcon(os.path.join(theme.ASSETS, "icon.ico")))
    if sys.platform == "win32":   # show our icon in the taskbar instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HandKeys.App")
    theme.load_fonts()
    cfg = Config()

    if not cfg["splash"]:
        from handkeys.window import MainWindow
        win = MainWindow(cfg)
        win.show()
        sys.exit(app.exec())

    from handkeys.splash import Splash
    splash = Splash(cfg["anim_speed"])
    splash.cancelled.connect(lambda: os._exit(0))   # X on the splash: quit right away
    splash.show()

    # load the heavy stuff while the intro plays; the bar shows real progress
    loaded = threading.Event()
    steps = [
        ("Loading OpenCV", "cv2", 0.20),
        ("Loading NumPy", "numpy", 0.27),
        ("Loading MediaPipe", "mediapipe.tasks.python.vision", 0.50),
        ("Loading keyboard control", "pynput", 0.55),
        ("Loading interface", "handkeys.window", 0.60),
    ]

    def preload():
        import importlib
        for text, module, frac in steps:
            splash.set_progress(text, splash.target)
            try:
                importlib.import_module(module)
            except Exception:
                pass
            splash.set_progress(text, frac)
        loaded.set()

    threading.Thread(target=preload, daemon=True).start()
    state = {}

    def done(status="Ready"):
        if "done" not in state:
            state["done"] = True
            splash.finish(status)

    def build():
        from handkeys.window import MainWindow
        from handkeys.vision import MODEL_PATH, list_cameras
        win = state["win"] = MainWindow(cfg)
        splash.exiting.connect(lambda: QTimer.singleShot(60, win.show))   # appear as the card bursts away
        # start the camera + hand tracking now, so it's live the moment the window opens
        splash.watch_modules = False
        src = cfg["camera_index"]
        if src == "url":
            cam = str(cfg["camera_url"])
        else:
            cam = dict(list_cameras()).get(src, "Camera %d" % (int(src) + 1))
        splash.set_progress("Opening camera", 0.66, cam)
        win.start_vision()
        v = win.vision
        v.camera_info.connect(lambda w, h: splash.set_progress("Loading hand model", 0.80, MODEL_PATH))
        v.status.connect(lambda text: text.startswith(("No camera", "Couldn't", "Type your")) and done(text))
        v.frame_ready.connect(lambda *a: "done" not in state and (splash.set_progress("Ready", 1.0, "%s - tracking live" % cam), done()))
        QTimer.singleShot(15000, done)   # never wait forever

    def check():
        if "building" in state or not loaded.is_set():
            return
        state["building"] = True
        poll.stop()
        splash.set_progress("Building window", 0.62)
        QTimer.singleShot(40, build)   # let one frame show the text first

    poll = QTimer()
    poll.timeout.connect(check)
    poll.start(30)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
