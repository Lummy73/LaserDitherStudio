@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title LaserDither Studio — Мастер установки (Windows TUI)
color 1F

cd /d "%~dp0"
set "INSTALL_NUMBA=1"
set "CREATE_SHORTCUT=1"

:MENU
cls
echo.
echo   ╔══════════════════════════════════════════════════════════════════════╗
echo   ║           LASERDITHER STUDIO — ПСЕВДОГРАФИЧЕСКИЙ УСТАНОВЩИК          ║
echo   ║      Подготовка PSD / TIFF / PNG / JPG для лазерной гравировки       ║
echo   ╠══════════════════════════════════════════════════════════════════════╣
echo   ║                                                                      ║
echo   ║   Выберите вариант установки:                                        ║
echo   ║                                                                      ║
echo   ║   [1] Полная установка (Рекомендуется)                               ║
echo   ║       • Создание виртуального окружения (.venv)                      ║
echo   ║       • Интерфейс PySide6, поддержка PSD/TIFF, NumPy, Pillow         ║
echo   ║       • Numba JIT (ускорение расчёта точек в 30 раз)                 ║
echo   ║       • Ярлык «LaserDither Studio» на Рабочем столе                  ║
echo   ║                                                                      ║
echo   ║   [2] Облегчённая установка (без Numba JIT)                          ║
echo   ║       • Базовые модули + ярлык на Рабочем столе                      ║
echo   ║                                                                      ║
echo   ║   [3] Выход                                                          ║
echo   ║                                                                      ║
echo   ╚══════════════════════════════════════════════════════════════════════╝
echo.
choice /c 123 /n /m "   Нажмите клавишу [1], [2] или [3]: "

if errorlevel 3 exit /b 0
if errorlevel 2 (
    set "INSTALL_NUMBA=0"
    goto CHECK_PYTHON
)
if errorlevel 1 (
    set "INSTALL_NUMBA=1"
    goto CHECK_PYTHON
)

:CHECK_PYTHON
call :DRAW_PROGRESS 5 "Проверка наличия Python 3 в системе..."
python --version >nul 2>&1
if errorlevel 1 (
    cls
    color 4F
    echo.
    echo   ╔══════════════════════════════════════════════════════════════════════╗
    echo   ║                         ОШИБКА: PYTHON НЕ НАЙДЕН                     ║
    echo   ╠══════════════════════════════════════════════════════════════════════╣
    echo   ║   Для работы программы требуется Python 3.10 или новее.              ║
    echo   ║   Скачайте его с python.org и при установке обязательно отметьте:    ║
    echo   ║   [v] Add python.exe to PATH                                         ║
    echo   ╚══════════════════════════════════════════════════════════════════════╝
    echo.
    pause
    exit /b 1
)

call :DRAW_PROGRESS 15 "Создание виртуального окружения (.venv)..."
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo   [ОШИБКА] Не удалось создать виртуальное окружение .venv
        pause
        exit /b 1
    )
)

call :DRAW_PROGRESS 35 "Обновление пакетного менеджера pip..."
".venv\Scripts\python.exe" -m pip install --upgrade pip setuptools wheel >nul 2>&1

call :DRAW_PROGRESS 60 "Установка PySide6, Pillow, NumPy и psd-tools (подождите 1-2 мин)..."
".venv\Scripts\pip.exe" install "PySide6>=6.6.0" "numpy>=1.24.0" "Pillow>=10.0.0" "psd-tools>=1.9.31" >nul 2>&1
if errorlevel 1 (
    color 4F
    echo.
    echo   [ОШИБКА] Сбой при установке пакетов. Проверьте подключение к Интернету.
    pause
    exit /b 1
)

if "%INSTALL_NUMBA%"=="1" (
    call :DRAW_PROGRESS 82 "Установка Numba JIT-компилятора..."
    ".venv\Scripts\pip.exe" install "numba>=0.58.0" >nul 2>&1
)

if "%CREATE_SHORTCUT%"=="1" (
    call :DRAW_PROGRESS 94 "Создание ярлыка на Рабочем столе..."
    powershell -NoProfile -Command ^
      "$ws = New-Object -ComObject WScript.Shell; " ^
      "$s = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\LaserDither Studio.lnk'); " ^
      "$s.TargetPath = '%~dp0run_windows.bat'; " ^
      "$s.WorkingDirectory = '%~dp0'; " ^
      "$s.Description = 'LaserDither Studio'; " ^
      "$s.Save()" >nul 2>&1
)

call :DRAW_PROGRESS 100 "Установка успешно завершена!"
timeout /t 1 /nobreak >nul

color 2F
cls
echo.
echo   ╔══════════════════════════════════════════════════════════════════════╗
echo   ║                   УСТАНОВКА УСПЕШНО ЗАВЕРШЕНА!                       ║
echo   ╠══════════════════════════════════════════════════════════════════════╣
echo   ║                                                                      ║
echo   ║   Теперь вы можете запустить программу двойным кликом по:            ║
echo   ║   • Ярлыку «LaserDither Studio» на Рабочем столе                     ║
echo   ║   • Файлу run_windows.bat в папке программы                          ║
echo   ║                                                                      ║
echo   ╚══════════════════════════════════════════════════════════════════════╝
echo.
pause
exit /b 0

:DRAW_PROGRESS
set "PCT=%~1"
set "MSG=%~2"
set /a "FILLED=PCT / 5"
set "BAR="
for /L %%i in (1,1,20) do (
    if %%i LEQ !FILLED! (
        set "BAR=!BAR!█"
    ) else (
        set "BAR=!BAR!░"
    )
)
cls
echo.
echo   ╔══════════════════════════════════════════════════════════════════════╗
echo   ║              УСТАНОВКА LASERDITHER STUDIO — ВЫПОЛНЕНИЕ               ║
echo   ╠══════════════════════════════════════════════════════════════════════╣
echo   ║                                                                      ║
echo   ║   Этап: !MSG!
echo   ║                                                                      ║
echo   ║   Прогресс: [!BAR!] !PCT!%%
echo   ║                                                                      ║
echo   ╚══════════════════════════════════════════════════════════════════════╝
echo.
exit /b 0