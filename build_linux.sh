#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "[1/4] Проверка виртуального окружения..."
if [ ! -x ".venv/bin/python" ]; then
    echo "Создаю .venv и устанавливаю зависимости..."
    python3 -m venv .venv
    ".venv/bin/pip" install -r requirements.txt
fi

echo "[2/4] Установка / обновление PyInstaller..."
".venv/bin/pip" install --upgrade "pyinstaller>=6.0.0"

echo "[3/4] Очистка старых артефактов сборки..."
rm -rf build dist LaserDitherStudio.spec

echo "[4/4] Сборка автономного ELF-бинарника..."
".venv/bin/pyinstaller" \
    --noconfirm \
    --clean \
    --onefile \
    --windowed \
    --name "LaserDitherStudio" \
    --collect-all numba \
    --collect-all llvmlite \
    --hidden-import psd_tools \
    --exclude-module tkinter \
    --exclude-module PySide6.QtWebEngineCore \
    --exclude-module PySide6.QtWebEngineWidgets \
    --exclude-module PySide6.QtQml \
    --exclude-module PySide6.QtQuick \
    --exclude-module PySide6.QtMultimedia \
    --exclude-module PySide6.Qt3DCore \
    --exclude-module PySide6.Qt3DRender \
    main.py

chmod +x "$SCRIPT_DIR/dist/LaserDitherStudio"

echo ""
echo "========================================================================"
echo "Сборка завершена: $SCRIPT_DIR/dist/LaserDitherStudio"
echo "========================================================================"