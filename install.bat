@echo off
chcp 65001 >nul
title Resolve Spotify Controller - install
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0install.py" %*
    goto done
)
where python >nul 2>nul
if %errorlevel%==0 (
    python "%~dp0install.py" %*
    goto done
)
echo.
echo Python 3 was not found.
echo Install it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" in the installer), then run this file again.

:done
echo.
pause
