from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

try:
    from numba import njit
    HAS_NUMBA = True
except ImportError:
    HAS_NUMBA = False
    def njit(*args, **kwargs):
        def wrapper(func):
            return func
        return wrapper


ALGORITHMS: Dict[str, str] = {
    "stucki": "Stucki (Чёткий, универсальный для дерева и кожи)",
    "floyd_steinberg": "Floyd-Steinberg (Классический, высокая детализация)",
    "jarvis": "Jarvis-Judice-Ninke (Плавные градиенты, металл/фото)",
    "atkinson": "Atkinson (Высокий контраст, сланец/камень/алюминий)",
    "burkes": "Burkes (Сбалансированный быстрый диффузионный)",
    "sierra3": "Sierra-3 (Мягкие полутона без «червяков»)",
    "sierra2": "Sierra-2 (Двухстрочный, хорош для картона/кожи)",
    "sierra_lite": "Sierra-Lite (Лёгкий и быстрый)",
    "bayer4": "Ordered Bayer 4×4 (Упорядоченная матрица)",
    "bayer8": "Ordered Bayer 8×8 (Мелкая регулярная сетка)",
    "bayer16": "Ordered Bayer 16×16 (Тонкая регулярная сетка)",
    "halftone_dot": "Halftone Dot Screen (Растровая точка под углом)",
    "threshold": "Simple Threshold (Жёсткий порог 1-bit)",
}


# Ядра диффузии ошибки: (dy_array, dx_array, weights_array)
_DIFFUSION_KERNELS: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {
    "floyd_steinberg": (
        np.array([0, 1, 1, 1], dtype=np.int32),
        np.array([1, -1, 0, 1], dtype=np.int32),
        np.array([7, 3, 5, 1], dtype=np.float32) / 16.0,
    ),
    "jarvis": (
        np.array([0, 0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2], dtype=np.int32),
        np.array([1, 2, -2, -1, 0, 1, 2, -2, -1, 0, 1, 2], dtype=np.int32),
        np.array([7, 5, 3, 5, 7, 5, 3, 1, 3, 5, 3, 1], dtype=np.float32) / 48.0,
    ),
    "stucki": (
        np.array([0, 0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2], dtype=np.int32),
        np.array([1, 2, -2, -1, 0, 1, 2, -2, -1, 0, 1, 2], dtype=np.int32),
        np.array([8, 4, 2, 4, 8, 4, 2, 1, 2, 4, 2, 1], dtype=np.float32) / 42.0,
    ),
    "atkinson": (
        np.array([0, 0, 1, 1, 1, 2], dtype=np.int32),
        np.array([1, 2, -1, 0, 1, 0], dtype=np.int32),
        np.array([1, 1, 1, 1, 1, 1], dtype=np.float32) / 8.0,
    ),
    "burkes": (
        np.array([0, 0, 1, 1, 1, 1, 1], dtype=np.int32),
        np.array([1, 2, -2, -1, 0, 1, 2], dtype=np.int32),
        np.array([8, 4, 2, 4, 8, 4, 2], dtype=np.float32) / 32.0,
    ),
    "sierra3": (
        np.array([0, 0, 1, 1, 1, 1, 1, 2, 2, 2], dtype=np.int32),
        np.array([1, 2, -2, -1, 0, 1, 2, -1, 0, 1], dtype=np.int32),
        np.array([5, 3, 2, 4, 5, 4, 2, 2, 3, 2], dtype=np.float32) / 32.0,
    ),
    "sierra2": (
        np.array([0, 0, 1, 1, 1, 1, 1], dtype=np.int32),
        np.array([1, 2, -2, -1, 0, 1, 2], dtype=np.int32),
        np.array([4, 3, 1, 2, 3, 2, 1], dtype=np.float32) / 16.0,
    ),
    "sierra_lite": (
        np.array([0, 1, 1], dtype=np.int32),
        np.array([1, -1, 0], dtype=np.int32),
        np.array([2, 1, 1], dtype=np.float32) / 4.0,
    ),
}


@njit(fastmath=True)
def _diffuse_error_kernel(
    img_f: np.ndarray,
    dy_arr: np.ndarray,
    dx_arr: np.ndarray,
    w_arr: np.ndarray,
    serpentine: bool,
    strength: float,
) -> np.ndarray:
    """JIT-компилируемое ядро диффузии ошибки (выполняется за ~10-20 мс на 4 Мп)."""
    h, w = img_f.shape
    burn_mask = np.zeros((h, w), dtype=np.bool_)
    n_k = len(w_arr)

    for y in range(h):
        reverse = serpentine and ((y & 1) == 1)
        if not reverse:
            for x in range(w):
                old_val = img_f[y, x]
                if old_val < 128.0:
                    burn_mask[y, x] = True
                    err = old_val * strength
                else:
                    burn_mask[y, x] = False
                    err = (old_val - 255.0) * strength

                for k in range(n_k):
                    ny = y + dy_arr[k]
                    nx = x + dx_arr[k]
                    if 0 <= ny < h and 0 <= nx < w:
                        img_f[ny, nx] += err * w_arr[k]
        else:
            for x in range(w - 1, -1, -1):
                old_val = img_f[y, x]
                if old_val < 128.0:
                    burn_mask[y, x] = True
                    err = old_val * strength
                else:
                    burn_mask[y, x] = False
                    err = (old_val - 255.0) * strength

                for k in range(n_k):
                    ny = y + dy_arr[k]
                    nx = x - dx_arr[k]
                    if 0 <= ny < h and 0 <= nx < w:
                        img_f[ny, nx] += err * w_arr[k]

    return burn_mask


def _generate_bayer_matrix(size: int) -> np.ndarray:
    """Рекурсивно строит матрицу Байера размера size x size (степень двойки)."""
    m = np.array([[0, 2], [3, 1]], dtype=np.float32)
    cur = 2
    while cur < size:
        m = np.block([
            [4 * m + 0, 4 * m + 2],
            [4 * m + 3, 4 * m + 1],
        ])
        cur *= 2
    return (m + 0.5) / (size * size) - 0.5


def _dither_bayer(gray: np.ndarray, size: int, bias: float) -> np.ndarray:
    h, w = gray.shape
    bayer = _generate_bayer_matrix(size) * 255.0
    tiled = np.tile(bayer, (h // size + 1, w // size + 1))[:h, :w]
    adjusted = gray.astype(np.float32) + tiled - bias
    return adjusted < 128.0


def _dither_halftone_dot(gray: np.ndarray, freq_px: float, angle_deg: float, bias: float) -> np.ndarray:
    """Амплитудно-частотный растр с круглыми/эллиптическими точками под заданным углом."""
    h, w = gray.shape
    period = max(2.5, float(freq_px))
    theta = np.deg2rad(float(angle_deg))
    cos_t = np.cos(theta)
    sin_t = np.sin(theta)

    y_idx, x_idx = np.ogrid[:h, :w]
    u = x_idx * cos_t + y_idx * sin_t
    v = -x_idx * sin_t + y_idx * cos_t

    k = (2.0 * np.pi) / period
    # Пятно в диапазоне [0, 255]
    spot = ((np.cos(k * u) + np.cos(k * v)) * 0.25 + 0.5) * 255.0
    return (gray.astype(np.float32) - bias) < spot


def remove_isolated_dots(burn_mask: np.ndarray) -> np.ndarray:
    """Удаляет одиночные пиксели прожига, у которых все 8 соседей пустые (защита от мусора)."""
    if burn_mask.shape[0] < 3 or burn_mask.shape[1] < 3:
        return burn_mask
    b = burn_mask.astype(np.uint8)
    neighbors = (
        b[:-2, :-2] + b[:-2, 1:-1] + b[:-2, 2:] +
        b[1:-1, :-2]               + b[1:-1, 2:] +
        b[2:, :-2]  + b[2:, 1:-1]  + b[2:, 2:]
    )
    cleaned = burn_mask.copy()
    cleaned[1:-1, 1:-1] &= (neighbors > 0)
    return cleaned


def apply_dithering(
    gray: np.ndarray,
    algorithm: str = "stucki",
    serpentine: bool = True,
    diffusion_strength: float = 100.0,
    threshold_bias: float = 0.0,
    despeckle_isolated: bool = True,
    halftone_freq: float = 6.0,
    halftone_angle: float = 45.0,
) -> np.ndarray:
    """
    Применяет выбранный алгоритм дитеринга.
    Возвращает булеву маску burn_mask (H, W): True = точка прожига лазером (чёрный), False = пропуск (белый).
    """
    algo = algorithm.lower()

    if algo == "threshold":
        burn_mask = (gray.astype(np.float32) - threshold_bias) < 128.0
    elif algo == "bayer4":
        burn_mask = _dither_bayer(gray, 4, threshold_bias)
    elif algo == "bayer8":
        burn_mask = _dither_bayer(gray, 8, threshold_bias)
    elif algo == "bayer16":
        burn_mask = _dither_bayer(gray, 16, threshold_bias)
    elif algo == "halftone_dot":
        burn_mask = _dither_halftone_dot(gray, halftone_freq, halftone_angle, threshold_bias)
    else:
        kernel = _DIFFUSION_KERNELS.get(algo, _DIFFUSION_KERNELS["stucki"])
        dy_arr, dx_arr, w_arr = kernel
        img_f = gray.astype(np.float32) - float(threshold_bias)
        strength = float(diffusion_strength) / 100.0
        burn_mask = _diffuse_error_kernel(img_f, dy_arr, dx_arr, w_arr, bool(serpentine), strength)

    if despeckle_isolated and algo != "threshold":
        burn_mask = remove_isolated_dots(burn_mask)

    return burn_mask
