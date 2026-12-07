from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Tuple

import numpy as np
from PIL import Image, ImageOps


SUPPORTED_EXTENSIONS = (
    ".psd", ".psb",
    ".tif", ".tiff",
    ".png", ".jpg", ".jpeg",
    ".bmp", ".webp", ".gif", ".tga", ".ico"
)

FILE_DIALOG_FILTER = (
    "Все поддерживаемые изображения (*.psd *.psb *.tif *.tiff *.png *.jpg *.jpeg *.bmp *.webp *.gif *.tga *.ico);;"
    "Adobe Photoshop (*.psd *.psb);;"
    "TIFF изображения (*.tif *.tiff);;"
    "PNG / JPEG / WebP / BMP (*.png *.jpg *.jpeg *.webp *.bmp);;"
    "Все файлы (*.*)"
)


@dataclass
class LoadedImage:
    filepath: str
    filename: str
    format_name: str
    original_mode: str
    rgb_array: np.ndarray      # shape (H, W, 3), dtype uint8
    dpi: Tuple[float, float]


def _composite_alpha_on_white(img: Image.Image) -> Image.Image:
    """Накладывает полупрозрачное изображение на белый фон (чтобы прозрачность не прожигалась лазером)."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        composited = Image.alpha_composite(white_bg, rgba)
        return composited.convert("RGB")
    return img.convert("RGB")


def _normalize_high_bit_depth(img: Image.Image) -> Image.Image:
    """Корректно конвертирует 16-bit и 32-bit TIFF/RAW в 8-bit RGB без клиппинга."""
    arr = np.array(img)
    if arr.dtype == np.uint16:
        arr8 = (arr >> 8).astype(np.uint8)
    elif np.issubdtype(arr.dtype, np.integer):
        max_val = max(int(arr.max()), 1)
        arr8 = np.clip((arr.astype(np.float32) / max_val) * 255.0, 0, 255).astype(np.uint8)
    elif np.issubdtype(arr.dtype, np.floating):
        max_val = float(arr.max())
        scale = 255.0 if max_val <= 1.0 else (255.0 / max(max_val, 1e-6))
        arr8 = np.clip(arr * scale, 0, 255).astype(np.uint8)
    else:
        return img.convert("RGB")

    if arr8.ndim == 2:
        return Image.fromarray(arr8, mode="L").convert("RGB")
    return Image.fromarray(arr8[:, :, :3], mode="RGB")


def load_image_file(filepath: str) -> LoadedImage:
    """Загружает PSD, TIFF и любые популярные растровые форматы в единый RGB uint8 массив."""
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Файл не найден: {filepath}")

    ext = os.path.splitext(filepath)[1].lower()
    filename = os.path.basename(filepath)
    dpi = (300.0, 300.0)
    format_name = ext.lstrip(".").upper() or "IMAGE"
    original_mode = "RGB"

    if ext in (".psd", ".psb"):
        try:
            from psd_tools import PSDImage
            psd = PSDImage.open(filepath)
            original_mode = str(psd.color_mode)
            format_name = "PSD"
            pil_img = psd.composite()
            if pil_img is None:
                pil_img = Image.open(filepath)
        except ImportError:
            pil_img = Image.open(filepath)
            format_name = "PSD (Pillow)"
    else:
        pil_img = Image.open(filepath)
        format_name = pil_img.format or format_name
        original_mode = pil_img.mode

        # Учитываем EXIF-ориентацию (важно для фото с камер и смартфонов)
        try:
            pil_img = ImageOps.exif_transpose(pil_img)
        except Exception:
            pass

    raw_dpi = pil_img.info.get("dpi")
    if isinstance(raw_dpi, (tuple, list)) and len(raw_dpi) >= 2:
        dx, dy = float(raw_dpi[0]), float(raw_dpi[1])
        if 10.0 <= dx <= 9600.0 and 10.0 <= dy <= 9600.0:
            dpi = (dx, dy)

    if pil_img.mode.startswith("I") or pil_img.mode == "F":
        rgb_img = _normalize_high_bit_depth(pil_img)
    elif pil_img.mode == "CMYK":
        rgb_img = pil_img.convert("RGB")
    else:
        rgb_img = _composite_alpha_on_white(pil_img)

    rgb_array = np.asarray(rgb_img, dtype=np.uint8)
    return LoadedImage(
        filepath=filepath,
        filename=filename,
        format_name=format_name,
        original_mode=original_mode,
        rgb_array=rgb_array,
        dpi=dpi,
    )
