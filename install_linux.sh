#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

TITLE="LaserDither Studio — Установка (Linux TUI)"

# Выбираем доступный TUI-движок (whiptail или dialog)
TUI_CMD=""
if command -v whiptail >/dev/null 2>&1; then
    TUI_CMD="whiptail"
elif command -v dialog >/dev/null 2>&1; then
    TUI_CMD="dialog"
fi

show_msg() {
    local text="$1"
    if [ -n "$TUI_CMD" ]; then
        $TUI_CMD --title "$TITLE" --msgbox "$text" 13 68
    else
        echo "╔══════════════════════════════════════════════════════════════╗"
        echo "║ $TITLE"
        echo "╠══════════════════════════════════════════════════════════════╣"
        printf "%b\n" "$text"
        echo "╚══════════════════════════════════════════════════════════════╝"
        read -rp "Нажмите Enter для продолжения..."
    fi
}

# 1. Приветствие
show_msg "Добро пожаловать в мастер установки LaserDither Studio!\n\nПрограмма подготовит изолированное виртуальное окружение (.venv), установит графический интерфейс PySide6, поддержку PSD/TIFF и JIT-ускорение для лазерного дитеринга."

# 2. Проверка Python 3
if ! command -v python3 >/dev/null 2>&1; then
    show_msg "ОШИБКА: Python 3 не найден в системе!\n\nУстановите его командой:\n  sudo apt install python3 python3-venv python3-pip"
    exit 1
fi

if ! python3 -m venv --help >/dev/null 2>&1; then
    show_msg "ОШИБКА: Модуль python3-venv не установлен!\n\nУстановите его командой:\n  sudo apt install python3-venv"
    exit 1
fi

# 3. Выбор компонентов через псевдографическое меню
INSTALL_NUMBA=1
CREATE_DESKTOP=1

if [ -n "$TUI_CMD" ]; then
    CHOICES=$($TUI_CMD --title "$TITLE" --checklist \
        "Выберите компоненты для установки (Пробел — выбор, Enter — далее):" 15 72 3 \
        "CORE" "Базовые модули (PySide6, Pillow, NumPy, psd-tools)" ON \
        "NUMBA" "Numba JIT-ускорение (дитеринг быстрее в 30 раз)" ON \
        "DESKTOP" "Создать ярлык в меню приложений Linux" ON \
        3>&1 1>&2 2>&3) || exit 0

    [[ "$CHOICES" == *"NUMBA"* ]] && INSTALL_NUMBA=1 || INSTALL_NUMBA=0
    [[ "$CHOICES" == *"DESKTOP"* ]] && CREATE_DESKTOP=1 || CREATE_DESKTOP=0
else
    echo "1) Базовые модули + Numba JIT + Ярлык [Рекомендуется]"
    echo "2) Только базовые модули (без Numba)"
    read -rp "Ваш выбор [1/2]: " ans
    if [ "$ans" = "2" ]; then
        INSTALL_NUMBA=0
    fi
fi

# 4. Установка с псевдографическим прогресс-баром
run_installation() {
    echo "10"
    echo "XXX"
    echo "Создание виртуального окружения Python (.venv)..."
    echo "XXX"
    python3 -m venv "$SCRIPT_DIR/.venv"

    echo "30"
    echo "XXX"
    echo "Обновление pip, setuptools и wheel..."
    echo "XXX"
    "$SCRIPT_DIR/.venv/bin/pip" install --upgrade pip setuptools wheel >/dev/null 2>&1

    echo "65"
    echo "XXX"
    echo "Установка PySide6, Pillow, NumPy и psd-tools (может занять 1-2 мин)..."
    echo "XXX"
    "$SCRIPT_DIR/.venv/bin/pip" install "PySide6>=6.6.0" "numpy>=1.24.0" "Pillow>=10.0.0" "psd-tools>=1.9.31" >/dev/null 2>&1

    if [ "$INSTALL_NUMBA" -eq 1 ]; then
        echo "85"
        echo "XXX"
        echo "Установка Numba JIT-компилятора..."
        echo "XXX"
        "$SCRIPT_DIR/.venv/bin/pip" install "numba>=0.58.0" >/dev/null 2>&1 || true
    fi

    echo "95"
    echo "XXX"
    echo "Настройка прав запуска и ярлыков..."
    echo "XXX"
    chmod +x "$SCRIPT_DIR/run_linux.sh" "$SCRIPT_DIR/main.py"

    if [ "$CREATE_DESKTOP" -eq 1 ]; then
        mkdir -p "$HOME/.local/share/applications"
        cat > "$HOME/.local/share/applications/laser-dither-studio.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LaserDither Studio
Comment=Подготовка изображений (PSD, TIFF, PNG, JPG) для лазерной гравировки
Exec="$SCRIPT_DIR/run_linux.sh"
Path=$SCRIPT_DIR
Terminal=false
Categories=Graphics;2DGraphics;RasterGraphics;
EOF
        chmod +x "$HOME/.local/share/applications/laser-dither-studio.desktop"
    fi

    echo "100"
    echo "XXX"
    echo "Установка успешно завершена!"
    echo "XXX"
    sleep 1
}

if [ -n "$TUI_CMD" ]; then
    run_installation | $TUI_CMD --title "$TITLE" --gauge "Подготовка к установке..." 9 72 0
else
    run_installation
fi

show_msg "Установка LaserDither Studio полностью завершена!\n\nДля запуска программы используйте скрипт:\n  ./run_linux.sh\nили найдите «LaserDither Studio» в меню приложений."