@echo off
REM ===================================================================
REM  Jailbird Scrim Bot - one-click launcher (Windows)
REM
REM  Just double-click this file. On the FIRST run it sets everything
REM  up (this takes a few minutes and needs internet). After that it
REM  starts instantly. Leave the black window open to keep the bot
REM  running; close it to stop the bot.
REM ===================================================================

REM Always run from the folder this script lives in.
cd /d "%~dp0"
title Jailbird Scrim Bot

echo ==========================================================
echo   Jailbird Scrim Bot launcher
echo ==========================================================
echo.

REM --- 1. Find Python -------------------------------------------------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo [ERROR] Python is not installed.
    echo.
    echo   Install Python 3.12 from https://www.python.org/downloads/
    echo   IMPORTANT: on the first screen, tick "Add python.exe to PATH".
    echo   Then double-click this file again.
    echo.
    pause
    exit /b 1
)

REM --- 2. Create the virtual environment on first run ----------------
if not exist ".venv\Scripts\python.exe" (
    echo First-time setup: creating the environment...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Could not create the environment. See the message above.
        pause
        exit /b 1
    )
    echo Installing the bot's requirements. This can take a few minutes...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Installing requirements failed. See the message above.
        pause
        exit /b 1
    )
    echo Setup complete.
    echo.
)

REM --- 3. Check the config exists ------------------------------------
if not exist ".env" (
    echo [ERROR] There is no .env file in this folder.
    echo.
    echo   The bot needs a .env file with the Discord token and channel id.
    echo   Ask the person who sent you the bot for it, put it in THIS folder,
    echo   then run this launcher again.
    echo.
    pause
    exit /b 1
)

REM --- 4. Run the bot, restarting it if it crashes ------------------
echo Starting the bot. Keep this window open. Close it to stop the bot.
echo.
:run
".venv\Scripts\python.exe" bot.py
echo.
echo The bot stopped (exit code %errorlevel%). Restarting in 5 seconds...
echo Close this window now if you want it to stay stopped.
timeout /t 5 >nul
goto run
