"""Where things live, whether running from source or from a built .exe.

* **Files shipped with the program** (icons, language files, the workflow
  template) are read from resource_dir(). Inside a one-file build that is a
  temporary folder Windows deletes on exit.
* **Files the user keeps** (settings.json, the queue, work folders, results)
  live under data_dir(): next to the .exe or the project folder, or one folder
  down when the .exe sits in EasyAI's folder.
"""
from __future__ import annotations

import sys
from pathlib import Path

#: The checked-out project, used whenever this is not a frozen build.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: Our own folder inside an EasyAI installation.
APP_FOLDER = "EasyUpscaler"

#: What shows that a folder is an EasyAI installation (built, or source).
EASYAI_MARKERS = ("EasyAI.exe", "EasyAI.py")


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
    """Files the user creates and expects to still be there tomorrow.

    EasyUpscaler Setup puts the .exe beside EasyAI.exe. EasyAI keeps its own
    settings.json there, so ours must not be: the two programs would read and
    overwrite the same file.
    """
    here = install_dir()
    if frozen() and any((here / marker).is_file() for marker in EASYAI_MARKERS):
        return here / APP_FOLDER
    return here
