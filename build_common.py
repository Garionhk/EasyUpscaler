"""What the EasyUpscaler build leaves out, and the .exe version details.

Same approach as EasyAI's build_common.py. Differences: EasyUpscaler really does use
numpy (frame blending, scene cuts), PyAV (reading and writing video) and the
ffmpeg binary from imageio-ffmpeg (putting the audio back), so those stay in.

This machine's Python also carries torch, opencv, scipy and friends. None of
them is imported by EasyUpscaler, but a stray optional import could drag gigabytes
into the build, so they are excluded explicitly.
"""
from __future__ import annotations

UNUSED_PACKAGES = [
    "torch", "torchvision", "torchaudio", "transformers", "tensorflow",
    "cv2", "scipy", "pandas", "sklearn", "numba", "onnxruntime",
    "matplotlib", "tkinter", "IPython", "jupyter", "notebook",
    "PIL", "cryptography", "yaml", "pytest", "_pytest",
]

UNUSED_QT = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.Qt3DCore",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtOpenGLWidgets",
]

EXCLUDES = UNUSED_PACKAGES + UNUSED_QT

#: The installer shows a log and a progress bar: no video, no frames, no sound.
SETUP_ONLY_EXCLUDES = [
    "numpy", "av", "imageio_ffmpeg", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
]

UNUSED_QT_LIBRARIES = ("qt6quick", "qt6qml", "qt6pdf", "qt6webengine")


def strip_unused(binaries):
    kept = []
    for entry in binaries:
        name = str(entry[0]).replace("\\", "/").rsplit("/", 1)[-1].lower()
        if any(name.startswith(unused) for unused in UNUSED_QT_LIBRARIES):
            continue
        kept.append(entry)
    print(f"[build_common] left out {len(binaries) - len(kept)} unused Qt libraries")
    return kept


def newest_source_time(project_dir) -> float:
    """When the program's source last changed, so Setup never packs an old build."""
    from pathlib import Path
    root = Path(project_dir)
    files = [root / "EasyUpscaler.py", root / "EasyUpscaler.spec"]
    for folder in ("app", "workflows", "assets"):
        files += [p for p in (root / folder).rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts]
    return max(p.stat().st_mtime for p in files)


def version_info(product: str, description: str, filename: str):
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable,
        VarFileInfo, VarStruct, VSVersionInfo,
    )
    from app import __version__

    numbers = tuple(int(part) for part in __version__.split(".")[:3])
    numbers = numbers + (0,) * (4 - len(numbers))
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F,
                          flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
                          date=(0, 0)),
        kids=[
            StringFileInfo([StringTable("040904B0", [
                StringStruct("CompanyName", "Garion Lab"),
                StringStruct("FileDescription", description),
                StringStruct("FileVersion", __version__),
                StringStruct("InternalName", product),
                StringStruct("LegalCopyright", "Apache License 2.0"),
                StringStruct("OriginalFilename", filename),
                StringStruct("ProductName", product),
                StringStruct("ProductVersion", __version__),
            ])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )
