# -*- mode: python ; coding: utf-8 -*-
"""RealVSR - built by "Build EXE.bat".

A one-folder build (dist\\RealVSR\\RealVSR.exe + _internal\\) rather than
EasyAI's one-file: PyAV, numpy, Qt and the ffmpeg binary are ~250 MB, and a
one-file exe would unpack all of that to a temp folder on every start.
"""
import sys

sys.path.insert(0, SPECPATH)
from build_common import EXCLUDES, strip_unused, version_info
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = [
    ('workflows', 'workflows'),
    ('assets/icons', 'assets/icons'),
    ('LICENSE', '.'),
]
datas += collect_data_files('imageio_ffmpeg', includes=['binaries/*'])
binaries = collect_dynamic_libs('av')

a = Analysis(
    ['RealVSR.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['websocket', 'av.video', 'av.audio'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
a.binaries = strip_unused(a.binaries)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='RealVSR',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/icons/RealVSR.ico'],
    version=version_info('RealVSR', 'RealVSR - video upscaling of any length', 'RealVSR.exe'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='RealVSR',
)
