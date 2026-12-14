@echo off
REM ===================================================================
REM  Builds RealVSR into dist\RealVSR\  (RealVSR.exe + _internal\)
REM
REM  No Python needed on the machine that runs it: copy the whole
REM  dist\RealVSR folder. Settings, queue, work files and results are
REM  kept next to RealVSR.exe, so put it somewhere you can write to.
REM
REM  "Build EXE.bat nopause" skips the Press-any-key at the end.
REM ===================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title Building RealVSR
set "HOLD=pause"
if /i "%~1"=="nopause" set "HOLD=rem"

set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto :no_python

%PY% -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo Installing PyInstaller, this happens once...
    %PY% -m pip install pyinstaller
    if errorlevel 1 goto :build_failed
)

echo Running the tests first...
%PY% -m pytest -q -p no:cacheprovider
if errorlevel 1 goto :tests_failed

if exist "build" rmdir /s /q "build"
if exist "dist\RealVSR" rmdir /s /q "dist\RealVSR"

echo Building RealVSR ...
%PY% -m PyInstaller --noconfirm --clean "RealVSR.spec"
if errorlevel 1 goto :build_failed
if exist "build" rmdir /s /q "build"

copy /y "README.md" "dist\RealVSR\README.md" >nul
copy /y "INSTALL.md" "dist\RealVSR\INSTALL.md" >nul
copy /y "LICENSE" "dist\RealVSR\LICENSE.txt" >nul
echo.
echo Done:  %~dp0dist\RealVSR\RealVSR.exe
echo Copy the whole dist\RealVSR folder - the .exe needs _internal\ beside it.
echo.
%HOLD%
exit /b 0

:tests_failed
echo.
echo Tests failed - not building. See the messages above.
%HOLD%
exit /b 1

:build_failed
echo.
echo Build failed. The messages above say why.
echo Usual causes: antivirus holding a file, or RealVSR.exe still running.
%HOLD%
exit /b 1

:no_python
echo Python is not installed, so nothing can be built.
%HOLD%
exit /b 1
