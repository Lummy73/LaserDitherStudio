from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Dict, Tuple

import numpy as np
from PIL import Image, ImageFilter


@dataclass
class ProcessingParams:
    # Геометрия и разрешение
    dpi: float = 300.0
    width_mm: float = 100.0
    height_mm: float = 100.0
    keep_aspect: bool = True
    resample_method: str = "lanczos"   # lanczos, bicubic, bilinear, nearest
    flip_h: bool = False
    flip_v: bool = False
    rotate_deg: int = 0                # 0, 90, 180, 270

    # Тональная предобработка
    grayscale_mode: str = "luminance"  # luminance, red, green, blue, average
    brightness: float = 0.0            # -100 .. +100
    contrast: float = 0.0              # -100 .. +100
    gamma: float = 1.0                 # 0.20 .. 3.50
    black_point: int = 0               # 0 .. 250
    white_point: int = 255             # 5 .. 255
    shadows: float = 0.0               # -100 .. +100
    highlights: float = 0.0            # -100 .. +100
    invert: bool = False

    # Детализация и фильтрация
    local_contrast: float = 0.0        # 0 .. 100 (локальный контраст текстур)
    denoise_radius: float = 0.0        # 0.0 .. 5.0
    sharpen_amount: float = 35.0       # 0 .. 300 %
    sharpen_radius: float = 1.2        # 0.3 .. 5.0

    # Дитеринг и параметры лазерной точки
    algorithm: str = "stucki"
    serpentine: bool = True
    diffusion_strength: float = 100.0  # 0 .. 120 %
    threshold_bias: float = 0.0        # -64 .. +64
    white_cutoff: int = 253            # 200 .. 255 (чистый белый фон без точек)
    despeckle_isolated: bool = True    # удаление одиночных шумовых точек
    halftone_freq: float = 6.0         # 3.0 .. 30.0 px (для halftone_dot)
    halftone_angle: float = 45.0       # 0.0 .. 90.0 deg

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProcessingParams":
        valid_keys = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)


RESAMPLE_MAP = {
    "lanczos": Image.Resampling.LANCZOS,
    "bicubic": Image.Resampling.BICUBIC,
    "bilinear": Image.Resampling.BILINEAR,
    "nearest": Image.Resampling.NEAREST,
}


def compute_target_pixels(width_mm: float, height_mm: float, dpi: float) -> Tuple[int, int]:
    px_w = max(1, int(round((width_mm / 25.4) * dpi)))
    px_h = max(1, int(round((height_mm / 25.4) * dpi)))
    return px_w, px_h


def preprocess_image(rgb_array: np.ndarray, params: ProcessingParams) -> np.ndarray:
    """
    Выполняет полный конвейер подготовки изображения перед дитерингом.
    Возвращает 2D массив оттенков серого (H, W) uint8.
    """
    pil_img = Image.fromarray(rgb_array, mode="RGB")

    # 1. Поворот и зеркалирование
    rot = int(params.rotate_deg) % 360
    if rot == 90:
        pil_img = pil_img.transpose(Image.Transpose.ROTATE_270)
    elif rot == 180:
        pil_img = pil_img.transpose(Image.Transpose.ROTATE_180)
    elif rot == 270:
        pil_img = pil_img.transpose(Image.Transpose.ROTATE_90)

    if params.flip_h:
        pil_img = pil_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if params.flip_v:
        pil_img = pil_img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    # 2. Масштабирование под физический размер (мм) и целевой DPI лазера
    target_w, target_h = compute_target_pixels(params.width_mm, params.height_mm, params.dpi)
    if pil_img.size != (target_w, target_h):
        resample = RESAMPLE_MAP.get(params.resample_method, Image.Resampling.LANCZOS)
        pil_img = pil_img.resize((target_w, target_h), resample=resample)

    # 3. Перевод в градации серого по выбранному каналу
    arr = np.asarray(pil_img, dtype=np.float32)
    mode = params.grayscale_mode
    if mode == "red":
        gray = arr[:, :, 0]
    elif mode == "green":
        gray = arr[:, :, 1]
    elif mode == "blue":
        gray = arr[:, :, 2]
    elif mode == "average":
        gray = (arr[:, :, 0] + arr[:, :, 1] + arr[:, :, 2]) / 3.0
    else:  # Rec.709 luminance
        gray = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]

    # 4. Шумоподавление (Gaussian Blur до повышения резкости)
    if params.denoise_radius > 0.05:
        g_pil = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8), mode="L")
        g_pil = g_pil.filter(ImageFilter.GaussianBlur(radius=float(params.denoise_radius)))
        gray = np.asarray(g_pil, dtype=np.float32)

    # 5. Локальный контраст (вытягивает мелкую фактуру шерсти, дерева, гравировки)
    if params.local_contrast > 0.5:
        radius = max(3.0, min(target_w, target_h) * 0.025)
        g_pil = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8), mode="L")
        blurred = np.asarray(g_pil.filter(ImageFilter.GaussianBlur(radius=radius)), dtype=np.float32)
        strength = (params.local_contrast / 100.0) * 1.15
        gray = gray + strength * (gray - blurred)

    # 6. Уровни (точка чёрного и точка белого)
    bp = float(min(params.black_point, params.white_point - 1))
    wp = float(max(params.white_point, bp + 1.0))
    gray = (gray - bp) * (255.0 / (wp - bp))
    gray = np.clip(gray, 0.0, 255.0)

    # 7. Яркость и контраст
    if abs(params.brightness) > 0.01:
        gray = gray + (params.brightness * 1.28)
    if abs(params.contrast) > 0.01:
        c = max(-99.0, min(99.0, params.contrast))
        factor = (259.0 * (c + 255.0)) / (255.0 * (259.0 - c))
        gray = factor * (gray - 128.0) + 128.0
    gray = np.clip(gray, 0.0, 255.0)

    # 8. Тени и света (нелинейная компрессия тонов)
    norm = gray / 255.0
    if abs(params.shadows) > 0.01:
        s = params.shadows / 100.0
        # Поднимает/опускает преимущественно тёмные полутона
        shadow_weight = (1.0 - norm) ** 2
        norm = norm + s * 0.35 * shadow_weight * norm * 2.0
    if abs(params.highlights) > 0.01:
        h = params.highlights / 100.0
        highlight_weight = norm ** 2
        norm = norm + h * 0.35 * highlight_weight * (1.0 - norm) * 2.0
    norm = np.clip(norm, 0.0, 1.0)

    # 9. Гамма-коррекция (компенсация тепловой кривой прожига материала)
    gamma = max(0.15, float(params.gamma))
    if abs(gamma - 1.0) > 0.005:
        norm = norm ** (1.0 / gamma)

    gray = np.clip(norm * 255.0, 0.0, 255.0)

    # 10. Повышение резкости (Unsharp Mask)
    if params.sharpen_amount > 0.5:
        g_pil = Image.fromarray(gray.astype(np.uint8), mode="L")
        g_pil = g_pil.filter(
            ImageFilter.UnsharpMask(
                radius=float(params.sharpen_radius),
                percent=int(round(params.sharpen_amount)),
                threshold=2,
            )
        )
        gray = np.asarray(g_pil, dtype=np.float32)

    # 11. Инверсия (для тёмных материалов: сланец, анодированный алюминий, чёрный акрил)
    if params.invert:
        gray = 255.0 - gray

    # 12. Отсечка чистого белого фона (чтобы лазер не ставил паразитные точки на пустом фоне)
    if params.white_cutoff < 255:
        gray = np.where(gray >= float(params.white_cutoff), 255.0, gray)

    return np.clip(gray, 0, 255).astype(np.uint8)
