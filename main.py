"""HandKeys - type and move the mouse with your hands, no keyboard needed."""
import os
import sys

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

from handkeys import theme
from handkeys.config import Config
from handkeys.window import MainWindow


def main():
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("HandKeys")
    app.setWindowIcon(QIcon(os.path.join(theme.ASSETS, "icon.ico")))
    if sys.platform == "win32":   # show our icon in the taskbar instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HandKeys.App")
    theme.load_fonts()
    win = MainWindow(Config())
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
