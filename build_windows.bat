@echo off
setlocal
title LaserDither Studio - Build Standalone EXE
cd /d "%~dp0"

echo [1/4] Checking virtual environment...
if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Creating .venv and installing dependencies...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv. Check Python installation.
        pause
        exit /b 1
    )
    ".venv\Scripts\pip.exe" install -r requirements.txt
)

echo [2/4] Installing / updating PyInstaller...
".venv\Scripts\pip.exe" install --upgrade "pyinstaller>=6.0.0"

echo [3/4] Cleaning previous build artifacts...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if exist "LaserDitherStudio.spec" del /q "LaserDitherStudio.spec"

echo [4/4] Building standalone EXE (this may take 1-3 minutes)...
".venv\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed --name "LaserDitherStudio" --collect-all numba --collect-all llvmlite --hidden-import psd_tools --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick --exclude-module PySide6.QtMultimedia --exclude-module PySide6.Qt3DCore --exclude-module PySide6.Qt3DRender main.py

if errorlevel 1 (
    echo.
    echo [ERROR] Build failed.
    pause
    exit /b 1
)

echo.
echo ========================================================================
echo Build completed successfully!
echo Output file: %~dp0dist\LaserDitherStudio.exe
echo ========================================================================
pause