@echo off
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\pythonw.exe" (
    echo [LOI] Khong tim thay backend\.venv\Scripts\pythonw.exe
    pause
    exit /b 1
)
start "" "backend\.venv\Scripts\pythonw.exe" "%~dp0desktop_app.py"
