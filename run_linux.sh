#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_PYTHON="$SCRIPT_DIR/.venv/bin/python"

if [ ! -x "$VENV_PYTHON" ]; then
    echo "[!] Виртуальное окружение не найдено. Запускаю мастер установки..."
    chmod +x "$SCRIPT_DIR/install_linux.sh"
    "$SCRIPT_DIR/install_linux.sh"
fi

exec "$VENV_PYTHON" "$SCRIPT_DIR/main.py" "$@"