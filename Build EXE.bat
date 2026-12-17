@echo off
REM ===================================================================
REM  Builds two things:
REM    dist\EasyUpscaler\           the program (EasyUpscaler.exe + EasyUpscaler_internal\)
REM    dist\EasyUpscaler Setup.exe  the installer, with the program inside it
REM
REM  No Python needed on the machine that runs it: copy the whole
REM  dist\EasyUpscaler folder. Settings, queue, work files and results are
REM  kept next to EasyUpscaler.exe, so put it somewhere you can write to.
REM
REM  "Build EXE.bat nopause" skips the Press-any-key at the end.
REM ===================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title Building EasyUpscaler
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
if exist "dist\EasyUpscaler" rmdir /s /q "dist\EasyUpscaler"
if exist "dist\EasyUpscaler Setup.exe" del /q "dist\EasyUpscaler Setup.exe"

echo Building EasyUpscaler ...
%PY% -m PyInstaller --noconfirm --clean "EasyUpscaler.spec"
if errorlevel 1 goto :build_failed

echo Building EasyUpscaler Setup ...
%PY% -m PyInstaller --noconfirm --clean "EasyUpscaler Setup.spec"
if errorlevel 1 goto :build_failed
if exist "build" rmdir /s /q "build"

copy /y "README.md" "dist\EasyUpscaler\README.md" >nul
copy /y "INSTALL.md" "dist\EasyUpscaler\INSTALL.md" >nul
copy /y "LICENSE" "dist\EasyUpscaler\LICENSE.txt" >nul
echo.
echo Done:  %~dp0dist\EasyUpscaler\EasyUpscaler.exe
echo Copy the whole dist\EasyUpscaler folder - the .exe needs EasyUpscaler_internal\ beside it.
echo Or give people:  %~dp0dist\EasyUpscaler Setup.exe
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
echo Usual causes: antivirus holding a file, or EasyUpscaler.exe still running.
%HOLD%
exit /b 1

:no_python
echo Python is not installed, so nothing can be built.
%HOLD%
exit /b 1
