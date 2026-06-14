@echo off
:: ============================================================
::  Baxter's Smart File Cabinet — quick launcher
::  Runs the app directly from source, so any edits you make
::  to the Python files are picked up immediately on next run.
::  No install or rebuild step required.
:: ============================================================

:: ── Path to the Python interpreter ──────────────────────────
:: Use the project venv (has PyQt6). Falls back to system python314 if absent.
set PYTHON=%~dp0.venv\Scripts\python.exe
if not exist "%PYTHON%" set PYTHON=c:\python314\python.exe

:: ── Project root (the folder this .bat lives in) ────────────
set ROOT=%~dp0
set ROOT=%ROOT:~0,-1%

:: ── Point Python at the src layout ──────────────────────────
set PYTHONPATH=%ROOT%\src

:: ── Change into the project root so relative paths work ─────
cd /d "%ROOT%"

echo Starting Baxter's Smart File Cabinet...
echo Source: %ROOT%\src
echo Python: %PYTHON%
echo.

"%PYTHON%" -m bsfc --ui

:: ── Keep the window open if the app crashed ─────────────────
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo *** App exited with error code %ERRORLEVEL% ***
    echo Press any key to close this window...
    pause >nul
)
