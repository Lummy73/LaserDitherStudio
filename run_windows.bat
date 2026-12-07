@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo Виртуальное окружение не найдено. Запуск мастера установки...
    call "%~dp0install_windows.bat"
    if not exist ".venv\Scripts\pythonw.exe" exit /b 1
)

if /i "%~1"=="--debug" (
    ".venv\Scripts\python.exe" "%~dp0main.py" %*
) else (
    start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py" %*
)