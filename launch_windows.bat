@echo off
REM ------------------------------------------------------------------
REM  S-Parameter Plotter launcher for Windows (uv-managed project)
REM
REM  Double-click to start. You can also drag .sNp files (or a folder)
REM  onto this file to open them straight away.
REM
REM  Needs uv:  winget install astral-sh.uv
REM  Each run does "uv sync --frozen", which creates/updates .venv from
REM  uv.lock (first run takes a minute; later runs are instant). uv uses
REM  the Python version in .python-version (3.14), and downloads it if
REM  it isn't installed.
REM
REM  Troubleshooting: run  "launch_windows.bat --console"  from a
REM  Command Prompt to keep a console window open and see any errors.
REM ------------------------------------------------------------------
setlocal
REM Run from this file's folder, so the launcher works wherever it is started.
cd /d "%~dp0" || (echo ERROR: could not change to the launcher's folder. & pause & exit /b 1)

where uv >nul 2>nul
if errorlevel 1 (
    echo ERROR: uv was not found on PATH.
    echo Install it with:  winget install astral-sh.uv
    echo then close this window and run the launcher again.
    pause
    exit /b 1
)

uv sync --frozen
if errorlevel 1 (
    echo.
    echo ERROR: uv sync failed. See the messages above.
    pause
    exit /b 1
)

if /i "%~1"=="--console" goto console

REM Paths below are relative: "cd /d %~dp0" above moved us to the project.
REM spgui-gui.exe is the windowless entry point uv installs from
REM pyproject.toml; pythonw.exe main.py is the fallback if it is missing.
REM (goto keeps %* out of parenthesised blocks, where a ")" in a dropped
REM file path would break the script.)
if exist ".venv\Scripts\spgui-gui.exe" goto gui_exe
if exist ".venv\Scripts\pythonw.exe" goto gui_pythonw
echo ERROR: .venv\Scripts was not created. Run "launch_windows.bat --console" to see why.
pause
exit /b 1

:gui_exe
start "" ".venv\Scripts\spgui-gui.exe" %*
exit /b 0

:gui_pythonw
start "" ".venv\Scripts\pythonw.exe" "main.py" %*
exit /b 0

:console
REM arguments after --console are passed on as files to open
uv run --frozen spgui %2 %3 %4 %5 %6 %7 %8 %9
pause
exit /b
