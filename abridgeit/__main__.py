"""Start the AbridgeIt GUI: python -m abridgeit"""
import sys
import threading


APP_ID = "AbridgeIt.App"          # Windows taskbar identity; the shortcut carries the same one


def warm_up() -> None:
    """Load the sentence splitter. NLTK brings in SciPy and scikit-learn, several seconds' worth, which the first
    narrated summary opened would otherwise wait for with its window frozen."""
    try:
        from .textprep import _punkt
        _punkt()
    except Exception:  # noqa: BLE001 - whatever needs it will try again, and say what's wrong
        pass


def main() -> int:
    from pathlib import Path

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .gui.main_window import MainWindow
    from .gui import theme
    from .settings import Settings

    if sys.platform == "win32":
        # Without this the windows group under "Python" on the taskbar, with Python's icon
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app = QApplication(sys.argv)
    app.setApplicationName("AbridgeIt")
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "gui" / "abridgeit.ico")))
    settings = Settings.load()
    theme.apply(app, settings.theme)
    window = MainWindow(settings)
    window.show()
    QTimer.singleShot(300, lambda: threading.Thread(target=warm_up, daemon=True).start())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
