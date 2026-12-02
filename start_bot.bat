@echo off
chcp 65001 > nul
title Antigravity Telegram Remote Controller
echo ========================================================
echo   Antigravity Telegram Remote Controller
echo   Workspace: I:\Projects\antigravity-tg-bot
echo ========================================================
echo.

cd /d "I:\Projects\antigravity-tg-bot"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found in .venv!
    pause
    exit /b 1
)

echo [*] Launching bot...
".venv\Scripts\python.exe" src\main.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Bot exited with error code %ERRORLEVEL%.
    pause
)
