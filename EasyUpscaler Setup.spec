# -*- mode: python ; coding: utf-8 -*-
"""EasyUpscaler Setup - one .exe with the whole program inside it.

Built by "Build EXE.bat" after EasyUpscaler, whose folder goes in as a single
zip. As loose files, Windows would unpack 320 MB to a temp folder every time
Setup is opened, before its window appears.
"""
import os
import sys
import zipfile

sys.path.insert(0, SPECPATH)
from build_common import EXCLUDES, SETUP_ONLY_EXCLUDES, newest_source_time, strip_unused, version_info
from setup.steps import APP_EXE, LIBRARIES, PAYLOAD

program = os.path.join(SPECPATH, 'dist', 'EasyUpscaler')
exe_path = os.path.join(program, APP_EXE)
if not os.path.isfile(exe_path) or not os.path.isdir(os.path.join(program, LIBRARIES)):
    raise SystemExit('dist\\EasyUpscaler is not built. Run "Build EXE.bat", which builds both.')
if os.path.getmtime(exe_path) < newest_source_time(SPECPATH):
    raise SystemExit('dist\\EasyUpscaler is older than the code, so this installer would carry '
                     'the previous program. Run "Build EXE.bat", which builds both.')

os.makedirs(os.path.join(SPECPATH, 'build'), exist_ok=True)
payload = os.path.join(SPECPATH, 'build', PAYLOAD)
with zipfile.ZipFile(payload, 'w', zipfile.ZIP_DEFLATED) as archive:
    archive.write(exe_path, APP_EXE)
    for folder, _dirs, files in os.walk(os.path.join(program, LIBRARIES)):
        for name in files:
            path = os.path.join(folder, name)
            archive.write(path, os.path.relpath(path, program))

a = Analysis(
    ['EasyUpscalerSetup.py'],
    pathex=[],
    binaries=[],
    datas=[(payload, '.'), ('assets/icons', 'assets/icons')],
    hiddenimports=['yaml'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[name for name in EXCLUDES if name != 'yaml'] + SETUP_ONLY_EXCLUDES,
    noarchive=False,
    optimize=0,
)
a.binaries = strip_unused(a.binaries)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='EasyUpscaler Setup',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=['assets/icons/EasyUpscaler.ico'],
    version=version_info('EasyUpscaler Setup', 'Installs EasyUpscaler into your EasyAI folder',
                         'EasyUpscaler Setup.exe'),
)
