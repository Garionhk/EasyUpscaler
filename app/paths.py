"""Where things live, whether running from source or from a built .exe.

* **Files shipped with the program** (icons, language files, the workflow
  template) are read from resource_dir(). Inside a one-file build that is a
  temporary folder Windows deletes on exit.
* **Files the user keeps** (settings.json, the queue, work folders, results)
  live under data_dir(), which is next to the .exe or the project folder.
"""
from __future__ import annotations

import sys
from pathlib import Path

#: The checked-out project, used whenever this is not a frozen build.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

APP_FOLDER = "RealVSR"


def frozen() -> bool:
    """True when running from a PyInstaller build rather than from source."""
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Read-only files that shipped inside the program."""
    if frozen():
        return Path(getattr(sys, "_MEIPASS", None) or Path(sys.executable).parent)
    return PROJECT_ROOT


def install_dir() -> Path:
    """The folder holding the program itself."""
    if frozen():
        return Path(sys.executable).parent
    return PROJECT_ROOT


def data_dir() -> Path:
    """Files the user creates and expects to still be there tomorrow."""
    return install_dir()
