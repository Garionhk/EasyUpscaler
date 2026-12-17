"""EasyUpscaler Setup - installs EasyUpscaler into an existing EasyAI folder.

Start it with:   python EasyUpscalerSetup.py

Run from source it fetches the models and writes the settings, but has no built
program to install. "Build EXE.bat" makes the real installer.
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

TITLE = "EasyUpscaler Setup"


def _report(problem: str) -> None:
    """There is no console, so a failure before the window exists needs a box."""
    if sys.stderr:
        print(problem, file=sys.stderr)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0, f"{TITLE} could not start.\n\n{problem}", TITLE, 0x10)
    except Exception:
        pass


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    from PySide6.QtWidgets import QApplication

    from app.ui import theme
    from setup.ui import SetupWindow

    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    theme.apply(app)
    window = SetupWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        _report(traceback.format_exc())
        sys.exit(1)
