from __future__ import annotations

import json
import os
import sys
from typing import Dict, List

from app.processor import ProcessingParams


def get_default_presets() -> Dict[str, ProcessingParams]:
    """Встроенные стартовые профили для популярных материалов лазерной гравировки."""
    return {
        "Фанера / Берёза (Stucki, 300 DPI)": ProcessingParams(
            dpi=300.0,
            gamma=1.18,
            contrast=8.0,
            sharpen_amount=45.0,
            sharpen_radius=1.2,
            algorithm="stucki",
            serpentine=True,
            white_cutoff=252,
            despeckle_isolated=True,
        ),
        "Чёрный сланец / Камень (Инверсия, Atkinson)": ProcessingParams(
            dpi=318.0,
            gamma=0.92,
            contrast=14.0,
            sharpen_amount=60.0,
            invert=True,
            algorithm="atkinson",
            serpentine=True,
            white_cutoff=253,
            despeckle_isolated=True,
        ),
        "Анодированный алюминий (Инверсия, Jarvis, 400 DPI)": ProcessingParams(
            dpi=400.0,
            gamma=0.95,
            contrast=12.0,
            sharpen_amount=85.0,
            sharpen_radius=1.0,
            invert=True,
            algorithm="jarvis",
            serpentine=True,
            white_cutoff=254,
            despeckle_isolated=True,
        ),
        "Акрил с обратной стороны (Зеркало + Инверсия)": ProcessingParams(
            dpi=318.0,
            flip_h=True,
            invert=True,
            gamma=1.05,
            sharpen_amount=50.0,
            algorithm="stucki",
            serpentine=True,
            white_cutoff=253,
        ),
        "Кожа / Картон (Sierra-2, 254 DPI)": ProcessingParams(
            dpi=254.0,
            gamma=1.28,
            brightness=6.0,
            sharpen_amount=30.0,
            algorithm="sierra2",
            serpentine=True,
            white_cutoff=250,
            despeckle_isolated=True,
        ),
        "Газетный растр / Поп-арт (Halftone Dot)": ProcessingParams(
            dpi=300.0,
            contrast=18.0,
            sharpen_amount=40.0,
            algorithm="halftone_dot",
            halftone_freq=6.5,
            halftone_angle=45.0,
            despeckle_isolated=False,
        ),
    }


def _resolve_default_profiles_dir() -> str:
    """
    Определяет каталог хранения профилей:
    - Для собранного бинарника (PyInstaller) — папка `profiles` рядом с исполняемым файлом.
    - Для запуска из исходников — папка `profiles` в корне проекта.
    - Если каталог недоступен для записи — резервная папка в профиле пользователя.
    """
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    primary_dir = os.path.join(base_dir, "profiles")
    try:
        os.makedirs(primary_dir, exist_ok=True)
        test_file = os.path.join(primary_dir, ".write_test")
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(test_file)
        return primary_dir
    except OSError:
        if sys.platform.startswith("win"):
            appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
            fallback_dir = os.path.join(appdata, "LaserDitherStudio", "profiles")
        else:
            xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
            fallback_dir = os.path.join(xdg_cfg, "LaserDitherStudio", "profiles")
        os.makedirs(fallback_dir, exist_ok=True)
        return fallback_dir


class ProfileManager:
    """Управляет сохранением, загрузкой и обменом профилями настроек в JSON."""

    def __init__(self, profiles_dir: str | None = None):
        if profiles_dir is None:
            profiles_dir = _resolve_default_profiles_dir()
        else:
            os.makedirs(profiles_dir, exist_ok=True)

        self.profiles_dir = profiles_dir
        self.filepath = os.path.join(self.profiles_dir, "profiles.json")
        self.profiles: Dict[str, ProcessingParams] = {}
        self.load_all()

    def load_all(self) -> None:
        if not os.path.isfile(self.filepath):
            self.profiles = get_default_presets()
            self.save_all()
            return

        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                raw = json.load(f)
            loaded: Dict[str, ProcessingParams] = {}
            for name, cfg in raw.items():
                if isinstance(cfg, dict):
                    loaded[name] = ProcessingParams.from_dict(cfg)
            self.profiles = loaded if loaded else get_default_presets()
        except Exception:
            self.profiles = get_default_presets()

    def save_all(self) -> None:
        os.makedirs(self.profiles_dir, exist_ok=True)
        serialized = {name: params.to_dict() for name, params in self.profiles.items()}
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(serialized, f, ensure_ascii=False, indent=2)

    def names(self) -> List[str]:
        return list(self.profiles.keys())

    def get(self, name: str) -> ProcessingParams:
        if name in self.profiles:
            return ProcessingParams.from_dict(self.profiles[name].to_dict())
        return ProcessingParams()

    def save_profile(self, name: str, params: ProcessingParams) -> None:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Имя профиля не может быть пустым.")
        self.profiles[clean_name] = ProcessingParams.from_dict(params.to_dict())
        self.save_all()

    def delete_profile(self, name: str) -> None:
        if name in self.profiles:
            del self.profiles[name]
            if not self.profiles:
                self.profiles = get_default_presets()
            self.save_all()

    def export_single_profile(self, name: str, target_json_path: str) -> None:
        params = self.get(name)
        payload = {"profile_name": name, "params": params.to_dict()}
        with open(target_json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def import_single_profile(self, source_json_path: str) -> str:
        with open(source_json_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if "params" in payload and isinstance(payload["params"], dict):
            name = str(payload.get("profile_name") or os.path.splitext(os.path.basename(source_json_path))[0])
            params = ProcessingParams.from_dict(payload["params"])
        elif isinstance(payload, dict):
            name = os.path.splitext(os.path.basename(source_json_path))[0]
            params = ProcessingParams.from_dict(payload)
        else:
            raise ValueError("Некорректный формат JSON профиля.")
        self.save_profile(name, params)
        return name
