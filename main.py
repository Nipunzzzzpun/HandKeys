"""HandKeys - type and move the mouse with your hands, no keyboard needed."""
import os
import sys
import threading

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
    splash.show()

    # load the heavy stuff (OpenCV, MediaPipe, ...) while the intro plays
    loaded = threading.Event()

    def preload():
        try:
            import handkeys.window  # noqa: F401  (pulls in cv2, numpy, pynput)
            from mediapipe.tasks.python import vision  # noqa: F401
        except Exception:
            pass
        loaded.set()

    threading.Thread(target=preload, daemon=True).start()
    state = {}

    def check():
        if "win" in state or not loaded.is_set() or not splash._intro_sent:
            return
        poll.stop()
        from handkeys.window import MainWindow
        win = state["win"] = MainWindow(cfg)
        splash.finish()
        # appear right as the card bursts away
        delay = max(0.0, (splash.exit_at - splash.now()) / splash.speed)
        QTimer.singleShot(int(delay * 1000) + 60, win.show)

    poll = QTimer()
    poll.timeout.connect(check)
    poll.start(30)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
