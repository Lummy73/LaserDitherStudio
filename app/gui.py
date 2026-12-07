from __future__ import annotations

import copy
import os
import time
from typing import Optional, Tuple

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QImage, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from app.dithering import ALGORITHMS, HAS_NUMBA, apply_dithering
from app.exporters import EXPORT_FORMATS, export_result
from app.image_loader import FILE_DIALOG_FILTER, LoadedImage, load_image_file
from app.processor import ProcessingParams, compute_target_pixels, preprocess_image
from app.profiles import ProfileManager


# Палитры симуляции материала гравировки: (цвет фона RGB, цвет прожига RGB)
MATERIAL_SIMULATIONS = {
    "bw": ("Чистый Ч/Б (Белый лист)", (255, 255, 255), (12, 12, 12)),
    "plywood": ("Берёзовая фанера", (228, 198, 152), (62, 36, 16)),
    "slate": ("Чёрный сланец / Камень", (48, 52, 58), (222, 226, 232)),
    "aluminum": ("Анодированный алюминий", (22, 24, 28), (236, 240, 245)),
}


class DitherWorker(QThread):
    """Фоновый поток расчёта предобработки и дитеринга без зависания интерфейса."""

    finished_job = Signal(int, object, object, float)  # request_id, gray_u8, burn_mask, elapsed_ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending: Optional[Tuple[int, np.ndarray, ProcessingParams]] = None
        self._running = True

    def submit(self, request_id: int, rgb_array: np.ndarray, params: ProcessingParams) -> None:
        self._pending = (request_id, rgb_array, copy.deepcopy(params))
        if not self.isRunning():
            self.start()

    def run(self) -> None:
        while self._running and self._pending is not None:
            job = self._pending
            self._pending = None
            req_id, rgb_arr, params = job
            t0 = time.perf_counter()
            gray = preprocess_image(rgb_arr, params)
            burn_mask = apply_dithering(
                gray=gray,
                algorithm=params.algorithm,
                serpentine=params.serpentine,
                diffusion_strength=params.diffusion_strength,
                threshold_bias=params.threshold_bias,
                despeckle_isolated=params.despeckle_isolated,
                halftone_freq=params.halftone_freq,
                halftone_angle=params.halftone_angle,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if self._pending is None:
                self.finished_job.emit(req_id, gray, burn_mask, elapsed_ms)


class SliderSpinRow(QWidget):
    """Связка QSlider + QDoubleSpinBox для точной и быстрой настройки параметров."""

    valueChanged = Signal(float)

    def __init__(
        self,
        minimum: float,
        maximum: float,
        value: float,
        step: float = 1.0,
        decimals: int = 0,
        suffix: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._scale = 10 ** decimals
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(round(minimum * self._scale)), int(round(maximum * self._scale)))
        self.slider.setValue(int(round(value * self._scale)))

        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(decimals)
        self.spin.setRange(minimum, maximum)
        self.spin.setSingleStep(step)
        self.spin.setValue(value)
        if suffix:
            self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(84)

        layout.addWidget(self.slider, stretch=1)
        layout.addWidget(self.spin)

        self.slider.valueChanged.connect(self._on_slider)
        self.spin.valueChanged.connect(self._on_spin)

    def _on_slider(self, iv: int) -> None:
        fv = iv / self._scale
        self.spin.blockSignals(True)
        self.spin.setValue(fv)
        self.spin.blockSignals(False)
        self.valueChanged.emit(fv)

    def _on_spin(self, fv: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(fv * self._scale)))
        self.slider.blockSignals(False)
        self.valueChanged.emit(fv)

    def value(self) -> float:
        return self.spin.value()

    def setValue(self, fv: float) -> None:
        self.slider.blockSignals(True)
        self.spin.blockSignals(True)
        self.spin.setValue(fv)
        self.slider.setValue(int(round(fv * self._scale)))
        self.slider.blockSignals(False)
        self.spin.blockSignals(False)


class PreviewCanvas(QWidget):
    """
    Интерактивный холст предпросмотра с:
    - Плавным зумом колесом мыши (вплоть до 2000% для инспекции отдельных точек лазера)
    - Панорамированием мышью
    - Перетаскиваемой шторкой сравнения «До / После»
    - Линейками в миллиметрах и симуляцией цвета материала
    """

    cursorMovedMm = Signal(float, float)
    zoomChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(420, 360)

        self._before_qimg: Optional[QImage] = None
        self._after_qimg: Optional[QImage] = None
        self._width_mm: float = 100.0
        self._height_mm: float = 100.0

        self._zoom: float = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._view_mode: str = "after"      # "after", "split", "before"
        self._split_ratio: float = 0.5      # 0.0 .. 1.0
        self._material_key: str = "bw"

        self._dragging_pan = False
        self._dragging_split = False
        self._last_mouse = QPointF(0.0, 0.0)
        self._ruler_size = 24

    def set_images(
        self,
        gray_u8: np.ndarray,
        burn_mask: np.ndarray,
        width_mm: float,
        height_mm: float,
        fit: bool = False,
    ) -> None:
        self._width_mm = max(0.1, width_mm)
        self._height_mm = max(0.1, height_mm)

        g_contig = np.ascontiguousarray(gray_u8, dtype=np.uint8)
        h, w = g_contig.shape
        q_before = QImage(g_contig.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
        self._before_qimg = q_before

        _, bg_rgb, fg_rgb = MATERIAL_SIMULATIONS.get(self._material_key, MATERIAL_SIMULATIONS["bw"])
        rgb_out = np.empty((h, w, 3), dtype=np.uint8)
        rgb_out[~burn_mask] = bg_rgb
        rgb_out[burn_mask] = fg_rgb
        rgb_contig = np.ascontiguousarray(rgb_out, dtype=np.uint8)
        q_after = QImage(rgb_contig.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
        self._after_qimg = q_after

        if fit:
            self.fit_to_window()
        else:
            self.update()

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        self.update()

    def set_material(self, material_key: str, gray_u8: Optional[np.ndarray], burn_mask: Optional[np.ndarray]) -> None:
        self._material_key = material_key
        if gray_u8 is not None and burn_mask is not None:
            self.set_images(gray_u8, burn_mask, self._width_mm, self._height_mm, fit=False)

    def fit_to_window(self) -> None:
        if self._after_qimg is None:
            return
        avail_w = max(50, self.width() - self._ruler_size - 32)
        avail_h = max(50, self.height() - self._ruler_size - 32)
        iw = max(1, self._after_qimg.width())
        ih = max(1, self._after_qimg.height())
        self._zoom = min(avail_w / iw, avail_h / ih)
        self._center_image()
        self.zoomChanged.emit(self._zoom)
        self.update()

    def set_zoom_100(self) -> None:
        self._zoom = 1.0
        self._center_image()
        self.zoomChanged.emit(self._zoom)
        self.update()

    def adjust_zoom(self, factor: float) -> None:
        new_zoom = max(0.05, min(20.0, self._zoom * factor))
        center = QPointF(
            self._ruler_size + (self.width() - self._ruler_size) * 0.5,
            self._ruler_size + (self.height() - self._ruler_size) * 0.5,
        )
        img_pt = (center - self._pan) / self._zoom
        self._zoom = new_zoom
        self._pan = center - img_pt * self._zoom
        self.zoomChanged.emit(self._zoom)
        self.update()

    def _center_image(self) -> None:
        if self._after_qimg is None:
            return
        iw = self._after_qimg.width() * self._zoom
        ih = self._after_qimg.height() * self._zoom
        cx = self._ruler_size + (self.width() - self._ruler_size - iw) * 0.5
        cy = self._ruler_size + (self.height() - self._ruler_size - ih) * 0.5
        self._pan = QPointF(cx, cy)

    def _split_screen_x(self) -> float:
        return self._ruler_size + (self.width() - self._ruler_size) * self._split_ratio

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(34, 36, 40))

        r = self._ruler_size
        canvas_rect = QRectF(r, r, self.width() - r, self.height() - r)
        painter.save()
        painter.setClipRect(canvas_rect)

        if self._after_qimg is None:
            painter.setPen(QColor(165, 170, 180))
            painter.drawText(
                canvas_rect,
                Qt.AlignmentFlag.AlignCenter,
                "Откройте изображение (PSD, TIFF, PNG, JPG, BMP, WebP)\nили перетащите файл в окно программы",
            )
            painter.restore()
            return

        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._zoom < 1.5)

        dest = QRectF(
            self._pan.x(),
            self._pan.y(),
            self._after_qimg.width() * self._zoom,
            self._after_qimg.height() * self._zoom,
        )

        painter.fillRect(dest.adjusted(4, 4, 4, 4), QColor(15, 16, 18, 160))

        if self._view_mode == "before" and self._before_qimg is not None:
            painter.drawImage(dest, self._before_qimg)
        elif self._view_mode == "split" and self._before_qimg is not None:
            sx = self._split_screen_x()
            painter.save()
            painter.setClipRect(QRectF(sx, r, self.width() - sx, self.height() - r))
            painter.drawImage(dest, self._after_qimg)
            painter.restore()

            painter.save()
            painter.setClipRect(QRectF(r, r, sx - r, self.height() - r))
            painter.drawImage(dest, self._before_qimg)
            painter.restore()

            painter.setPen(QPen(QColor(0, 185, 255), 2))
            painter.drawLine(QPointF(sx, r), QPointF(sx, self.height()))
            cy = r + (self.height() - r) * 0.5
            painter.setBrush(QColor(0, 185, 255))
            painter.drawEllipse(QPointF(sx, cy), 12, 12)
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(QRectF(sx - 12, cy - 12, 24, 24), Qt.AlignmentFlag.AlignCenter, "⇄")
        else:
            painter.drawImage(dest, self._after_qimg)

        painter.restore()
        self._draw_rulers(painter)

    def _draw_rulers(self, painter: QPainter) -> None:
        r = self._ruler_size
        painter.fillRect(0, 0, self.width(), r, QColor(45, 48, 54))
        painter.fillRect(0, 0, r, self.height(), QColor(45, 48, 54))
        painter.fillRect(0, 0, r, r, QColor(36, 38, 43))

        if self._after_qimg is None:
            return

        px_per_mm = (self._after_qimg.width() * self._zoom) / self._width_mm
        if px_per_mm <= 0.05:
            return

        step_mm = 10.0
        for candidate in (1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0):
            if candidate * px_per_mm >= 45.0:
                step_mm = candidate
                break

        font = QFont()
        font.setPointSize(7)
        painter.setFont(font)
        painter.setPen(QColor(190, 195, 205))

        start_mm_x = max(0.0, ((r - self._pan.x()) / px_per_mm) // step_mm * step_mm)
        end_mm_x = min(self._width_mm + step_mm, (self.width() - self._pan.x()) / px_per_mm)
        mm = start_mm_x
        while mm <= end_mm_x:
            sx = self._pan.x() + mm * px_per_mm
            if sx >= r:
                painter.drawLine(QPointF(sx, r - 7), QPointF(sx, r))
                painter.drawText(QPointF(sx + 2, r - 9), f"{mm:g}")
            mm += step_mm

        start_mm_y = max(0.0, ((r - self._pan.y()) / px_per_mm) // step_mm * step_mm)
        end_mm_y = min(self._height_mm + step_mm, (self.height() - self._pan.y()) / px_per_mm)
        mm = start_mm_y
        while mm <= end_mm_y:
            sy = self._pan.y() + mm * px_per_mm
            if sy >= r:
                painter.drawLine(QPointF(r - 7, sy), QPointF(r, sy))
                painter.drawText(QPointF(2, sy - 2), f"{mm:g}")
            mm += step_mm

    def wheelEvent(self, event) -> None:
        if self._after_qimg is None:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.18 if delta > 0 else (1.0 / 1.18)
        mouse_pos = event.position()
        img_pt = (mouse_pos - self._pan) / self._zoom
        self._zoom = max(0.05, min(20.0, self._zoom * factor))
        self._pan = mouse_pos - img_pt * self._zoom
        self.zoomChanged.emit(self._zoom)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._view_mode == "split" and abs(pos.x() - self._split_screen_x()) <= 14:
                self._dragging_split = True
                self.setCursor(Qt.CursorShape.SplitHCursor)
            else:
                self._dragging_pan = True
                self._last_mouse = pos
                self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._dragging_split:
            avail = max(1.0, float(self.width() - self._ruler_size))
            self._split_ratio = max(0.02, min(0.98, (pos.x() - self._ruler_size) / avail))
            self.update()
        elif self._dragging_pan:
            self._pan += pos - self._last_mouse
            self._last_mouse = pos
            self.update()
        else:
            if self._view_mode == "split" and abs(pos.x() - self._split_screen_x()) <= 14:
                self.setCursor(Qt.CursorShape.SplitHCursor)
            else:
                self.setCursor(Qt.CursorShape.OpenHandCursor)

        if self._after_qimg is not None and self._after_qimg.width() > 0:
            ix = (pos.x() - self._pan.x()) / self._zoom
            iy = (pos.y() - self._pan.y()) / self._zoom
            x_mm = (ix / self._after_qimg.width()) * self._width_mm
            y_mm = (iy / self._after_qimg.height()) * self._height_mm
            self.cursorMovedMm.emit(x_mm, y_mm)

    def mouseReleaseEvent(self, event) -> None:
        self._dragging_pan = False
        self._dragging_split = False
        self.setCursor(Qt.CursorShape.OpenHandCursor)


class MainWindow(QMainWindow):
    """Главное окно LaserDither Studio с нативным интерфейсом PySide6."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("LaserDither Studio — Подготовка изображений для лазерной гравировки")
        self.resize(1380, 860)
        self.setAcceptDrops(True)

        self.profile_mgr = ProfileManager()
        self.params = self.profile_mgr.get(self.profile_mgr.names()[0])
        self.loaded_image: Optional[LoadedImage] = None
        self._aspect_ratio: float = 1.0
        self._request_counter: int = 0
        self._last_gray: Optional[np.ndarray] = None
        self._last_burn_mask: Optional[np.ndarray] = None
        self._fit_next_render: bool = False
        self._dark_theme: bool = False

        self.worker = DitherWorker(self)
        self.worker.finished_job.connect(self._on_render_finished)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(75)
        self._debounce_timer.timeout.connect(self._dispatch_render)

        self._build_ui()
        self._sync_ui_from_params()

    # ---------------------- Построение интерфейса ----------------------

    def _build_ui(self) -> None:
        self.canvas = PreviewCanvas()
        self._build_toolbar()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.canvas.cursorMovedMm.connect(self._on_cursor_moved)
        self.canvas.zoomChanged.connect(self._on_zoom_changed)
        splitter.addWidget(self.canvas)

        right_panel = self._build_right_panel()
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([940, 440])

        self.setCentralWidget(splitter)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.lbl_file_info = QLabel("Файл не открыт")
        self.lbl_dims_info = QLabel("")
        self.lbl_dots_info = QLabel("")
        self.lbl_cursor_info = QLabel("X: 0.0 мм | Y: 0.0 мм")

        self.status_bar.addWidget(self.lbl_file_info, stretch=2)
        self.status_bar.addPermanentWidget(self.lbl_dims_info)
        self.status_bar.addPermanentWidget(self.lbl_dots_info)
        self.status_bar.addPermanentWidget(self.lbl_cursor_info)

    def _build_toolbar(self) -> None:
        tb = QToolBar("Главная панель")
        tb.setMovable(False)
        self.addToolBar(tb)

        act_open = QAction("📂 Открыть изображение", self)
        act_open.setShortcut(QKeySequence.StandardKey.Open)
        act_open.triggered.connect(self.open_image_dialog)
        tb.addAction(act_open)

        act_export = QAction("💾 Экспортировать...", self)
        act_export.setShortcut(QKeySequence("Ctrl+E"))
        act_export.triggered.connect(self.export_dialog)
        tb.addAction(act_export)

        tb.addSeparator()

        act_fit = QAction("⬜ Вписать", self)
        act_fit.setShortcut(QKeySequence("Ctrl+0"))
        act_fit.triggered.connect(self.canvas.fit_to_window)
        tb.addAction(act_fit)

        act_100 = QAction("🔍 100% (1:1)", self)
        act_100.setShortcut(QKeySequence("Ctrl+1"))
        act_100.triggered.connect(self.canvas.set_zoom_100)
        tb.addAction(act_100)

        act_zoom_in = QAction("➕", self)
        act_zoom_in.triggered.connect(lambda: self.canvas.adjust_zoom(1.25))
        tb.addAction(act_zoom_in)

        act_zoom_out = QAction("➖", self)
        act_zoom_out.triggered.connect(lambda: self.canvas.adjust_zoom(0.8))
        tb.addAction(act_zoom_out)

        self.lbl_zoom = QLabel(" 100% ")
        tb.addWidget(self.lbl_zoom)

        tb.addSeparator()

        tb.addWidget(QLabel(" Режим просмотра: "))
        self.cmb_view_mode = QComboBox()
        self.cmb_view_mode.addItem("Результат (1-bit лазер)", "after")
        self.cmb_view_mode.addItem("Шторка До / После", "split")
        self.cmb_view_mode.addItem("Предобработка (Ч/Б)", "before")
        self.cmb_view_mode.currentIndexChanged.connect(self._on_view_mode_changed)
        tb.addWidget(self.cmb_view_mode)

        tb.addSeparator()

        tb.addWidget(QLabel(" Материал: "))
        self.cmb_material = QComboBox()
        for key, (label, _, _) in MATERIAL_SIMULATIONS.items():
            self.cmb_material.addItem(label, key)
        self.cmb_material.currentIndexChanged.connect(self._on_material_changed)
        tb.addWidget(self.cmb_material)

        tb.addSeparator()

        act_theme = QAction("🌗 Тема окна", self)
        act_theme.triggered.connect(self._toggle_theme)
        tb.addAction(act_theme)

    def _build_right_panel(self) -> QWidget:
        container = QWidget()
        container.setMinimumWidth(410)
        container.setMaximumWidth(520)
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(6, 6, 6, 6)
        vbox.setSpacing(6)

        prof_box = QGroupBox("Профили настроек")
        prof_layout = QVBoxLayout(prof_box)

        row1 = QHBoxLayout()
        self.cmb_profiles = QComboBox()
        self._reload_profile_combo()
        self.cmb_profiles.currentIndexChanged.connect(self._on_profile_selected)
        row1.addWidget(self.cmb_profiles, stretch=1)

        btn_save_prof = QPushButton("Сохранить")
        btn_save_prof.setToolTip("Перезаписать текущий профиль текущими настройками")
        btn_save_prof.clicked.connect(self._save_current_profile)
        row1.addWidget(btn_save_prof)

        btn_new_prof = QPushButton("Новый...")
        btn_new_prof.clicked.connect(self._save_as_new_profile)
        row1.addWidget(btn_new_prof)

        row2 = QHBoxLayout()
        btn_del_prof = QPushButton("Удалить")
        btn_del_prof.clicked.connect(self._delete_current_profile)
        btn_imp_prof = QPushButton("Импорт JSON")
        btn_imp_prof.clicked.connect(self._import_profile)
        btn_exp_prof = QPushButton("Экспорт JSON")
        btn_exp_prof.clicked.connect(self._export_profile)
        row2.addWidget(btn_del_prof)
        row2.addWidget(btn_imp_prof)
        row2.addWidget(btn_exp_prof)

        prof_layout.addLayout(row1)
        prof_layout.addLayout(row2)
        vbox.addWidget(prof_box)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._wrap_scroll(self._build_tab_geometry()), "1. Размер / DPI")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_tone()), "2. Тон / Резкость")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_dither()), "3. Дитеринг")
        self.tabs.addTab(self._wrap_scroll(self._build_tab_export()), "4. Экспорт")
        vbox.addWidget(self.tabs, stretch=1)

        engine_text = (
            "Движок дитеринга: Numba JIT (нативное машинное ускорение)"
            if HAS_NUMBA
            else "Движок дитеринга: NumPy (установите numba для 30x ускорения)"
        )
        lbl_engine = QLabel(engine_text)
        lbl_engine.setStyleSheet("color: gray; font-size: 11px;")
        vbox.addWidget(lbl_engine)

        return container

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(widget)
        return scroll

    def _build_tab_geometry(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        grp_res = QGroupBox("Разрешение лазера (DPI)")
        form_res = QFormLayout(grp_res)

        self.cmb_dpi_preset = QComboBox()
        self.cmb_dpi_preset.addItem("254 DPI (шаг точки 0.10 мм — дерево/кожа)", 254.0)
        self.cmb_dpi_preset.addItem("300 DPI (шаг точки 0.085 мм — универсальный)", 300.0)
        self.cmb_dpi_preset.addItem("318 DPI (шаг точки 0.08 мм — стандарт LightBurn)", 318.0)
        self.cmb_dpi_preset.addItem("400 DPI (шаг точки 0.063 мм — высокая чёткость)", 400.0)
        self.cmb_dpi_preset.addItem("500 DPI (шаг точки 0.05 мм — металл/микродетали)", 500.0)
        self.cmb_dpi_preset.addItem("600 DPI (шаг точки 0.042 мм — сверхвысокий)", 600.0)
        self.cmb_dpi_preset.currentIndexChanged.connect(self._on_dpi_preset_changed)
        form_res.addRow("Пресет DPI:", self.cmb_dpi_preset)

        self.spin_dpi = QDoubleSpinBox()
        self.spin_dpi.setRange(50.0, 2400.0)
        self.spin_dpi.setDecimals(1)
        self.spin_dpi.setSuffix(" DPI")
        self.spin_dpi.valueChanged.connect(self._on_geometry_changed)
        form_res.addRow("Точный DPI:", self.spin_dpi)

        self.lbl_dot_pitch = QLabel("Шаг точки: 0.085 мм")
        form_res.addRow("", self.lbl_dot_pitch)
        layout.addWidget(grp_res)

        grp_size = QGroupBox("Физические размеры гравировки (мм)")
        form_size = QFormLayout(grp_size)

        self.spin_width_mm = QDoubleSpinBox()
        self.spin_width_mm.setRange(1.0, 3000.0)
        self.spin_width_mm.setDecimals(2)
        self.spin_width_mm.setSuffix(" мм")
        self.spin_width_mm.valueChanged.connect(self._on_width_mm_changed)
        form_size.addRow("Ширина:", self.spin_width_mm)

        self.spin_height_mm = QDoubleSpinBox()
        self.spin_height_mm.setRange(1.0, 3000.0)
        self.spin_height_mm.setDecimals(2)
        self.spin_height_mm.setSuffix(" мм")
        self.spin_height_mm.valueChanged.connect(self._on_height_mm_changed)
        form_size.addRow("Высота:", self.spin_height_mm)

        self.chk_keep_aspect = QCheckBox("Сохранять пропорции сторон")
        self.chk_keep_aspect.setChecked(True)
        self.chk_keep_aspect.toggled.connect(self._on_geometry_changed)
        form_size.addRow("", self.chk_keep_aspect)

        self.cmb_resample = QComboBox()
        self.cmb_resample.addItem("Lanczos (максимальная чёткость деталей)", "lanczos")
        self.cmb_resample.addItem("Bicubic (плавные переходы)", "bicubic")
        self.cmb_resample.addItem("Bilinear (мягкий)", "bilinear")
        self.cmb_resample.addItem("Nearest (пиксель-в-пиксель без сглаживания)", "nearest")
        self.cmb_resample.currentIndexChanged.connect(self._on_geometry_changed)
        form_size.addRow("Интерполяция:", self.cmb_resample)

        self.lbl_pixel_matrix = QLabel("Матрица прожига: 1181 × 1181 px")
        form_size.addRow("", self.lbl_pixel_matrix)
        layout.addWidget(grp_size)

        grp_trans = QGroupBox("Ориентация и зеркалирование")
        v_trans = QVBoxLayout(grp_trans)
        self.chk_flip_h = QCheckBox("Зеркало по горизонтали (для гравировки с тыльной стороны)")
        self.chk_flip_h.toggled.connect(self._on_geometry_changed)
        self.chk_flip_v = QCheckBox("Зеркало по вертикали")
        self.chk_flip_v.toggled.connect(self._on_geometry_changed)

        row_rot = QHBoxLayout()
        row_rot.addWidget(QLabel("Поворот:"))
        self.cmb_rotate = QComboBox()
        for deg in (0, 90, 180, 270):
            self.cmb_rotate.addItem(f"{deg}°", deg)
        self.cmb_rotate.currentIndexChanged.connect(self._on_rotate_changed)
        row_rot.addWidget(self.cmb_rotate, stretch=1)

        v_trans.addWidget(self.chk_flip_h)
        v_trans.addWidget(self.chk_flip_v)
        v_trans.addLayout(row_rot)
        layout.addWidget(grp_trans)

        layout.addStretch(1)
        return w

    def _build_tab_tone(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        grp_tone = QGroupBox("Тональная коррекция и уровни")
        form = QFormLayout(grp_tone)

        self.cmb_gray_mode = QComboBox()
        self.cmb_gray_mode.addItem("Стандартная яркость (Rec.709)", "luminance")
        self.cmb_gray_mode.addItem("Красный канал (осветляет тёплые тона/кожу)", "red")
        self.cmb_gray_mode.addItem("Зелёный канал (высокая чёткость)", "green")
        self.cmb_gray_mode.addItem("Синий канал (усиливает контраст неба/теней)", "blue")
        self.cmb_gray_mode.addItem("Среднее RGB", "average")
        self.cmb_gray_mode.currentIndexChanged.connect(self._on_params_ui_changed)
        form.addRow("Канал Ч/Б:", self.cmb_gray_mode)

        self.sl_brightness = SliderSpinRow(-100, 100, 0, step=1)
        self.sl_brightness.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Яркость:", self.sl_brightness)

        self.sl_contrast = SliderSpinRow(-100, 100, 0, step=1)
        self.sl_contrast.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Контраст:", self.sl_contrast)

        self.sl_gamma = SliderSpinRow(0.20, 3.50, 1.00, step=0.05, decimals=2)
        self.sl_gamma.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Гамма:", self.sl_gamma)

        self.sl_black_pt = SliderSpinRow(0, 240, 0, step=1)
        self.sl_black_pt.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Точка чёрного:", self.sl_black_pt)

        self.sl_white_pt = SliderSpinRow(15, 255, 255, step=1)
        self.sl_white_pt.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Точка белого:", self.sl_white_pt)

        self.sl_shadows = SliderSpinRow(-100, 100, 0, step=1)
        self.sl_shadows.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Тени:", self.sl_shadows)

        self.sl_highlights = SliderSpinRow(-100, 100, 0, step=1)
        self.sl_highlights.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Света:", self.sl_highlights)

        self.chk_invert = QCheckBox("Инвертировать тона (для сланца, камня, чёрного металла)")
        self.chk_invert.toggled.connect(self._on_params_ui_changed)
        form.addRow("", self.chk_invert)
        layout.addWidget(grp_tone)

        grp_det = QGroupBox("Детализация и фильтрация шума")
        form_det = QFormLayout(grp_det)

        self.sl_local_contrast = SliderSpinRow(0, 100, 0, step=1, suffix="%")
        self.sl_local_contrast.valueChanged.connect(self._on_params_ui_changed)
        form_det.addRow("Лок. контраст:", self.sl_local_contrast)

        self.sl_denoise = SliderSpinRow(0.0, 5.0, 0.0, step=0.1, decimals=1, suffix=" px")
        self.sl_denoise.valueChanged.connect(self._on_params_ui_changed)
        form_det.addRow("Шумодав:", self.sl_denoise)

        self.sl_sharpen = SliderSpinRow(0, 300, 35, step=5, suffix="%")
        self.sl_sharpen.valueChanged.connect(self._on_params_ui_changed)
        form_det.addRow("Резкость:", self.sl_sharpen)

        self.sl_sharpen_rad = SliderSpinRow(0.3, 5.0, 1.2, step=0.1, decimals=1, suffix=" px")
        self.sl_sharpen_rad.valueChanged.connect(self._on_params_ui_changed)
        form_det.addRow("Радиус резкости:", self.sl_sharpen_rad)

        layout.addWidget(grp_det)
        layout.addStretch(1)
        return w

    def _build_tab_dither(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        grp_alg = QGroupBox("Алгоритм преобразования в точки")
        form = QFormLayout(grp_alg)

        self.cmb_algo = QComboBox()
        for key, label in ALGORITHMS.items():
            self.cmb_algo.addItem(label, key)
        self.cmb_algo.currentIndexChanged.connect(self._on_params_ui_changed)
        form.addRow("Алгоритм:", self.cmb_algo)

        self.chk_serpentine = QCheckBox("Змейка (Serpentine scan — убирает артефакты полос)")
        self.chk_serpentine.setChecked(True)
        self.chk_serpentine.toggled.connect(self._on_params_ui_changed)
        form.addRow("", self.chk_serpentine)

        self.sl_diffusion = SliderSpinRow(0, 120, 100, step=1, suffix="%")
        self.sl_diffusion.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Сила диффузии:", self.sl_diffusion)

        self.sl_bias = SliderSpinRow(-64, 64, 0, step=1)
        self.sl_bias.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Смещение порога:", self.sl_bias)

        self.sl_white_cutoff = SliderSpinRow(200, 255, 253, step=1)
        self.sl_white_cutoff.valueChanged.connect(self._on_params_ui_changed)
        form.addRow("Отсечка белого:", self.sl_white_cutoff)

        self.chk_despeckle = QCheckBox("Удалять одиночные шумовые точки в светах")
        self.chk_despeckle.setChecked(True)
        self.chk_despeckle.toggled.connect(self._on_params_ui_changed)
        form.addRow("", self.chk_despeckle)
        layout.addWidget(grp_alg)

        self.grp_halftone = QGroupBox("Настройки Halftone Dot Screen")
        form_ht = QFormLayout(self.grp_halftone)

        self.sl_ht_freq = SliderSpinRow(3.0, 30.0, 6.0, step=0.5, decimals=1, suffix=" px")
        self.sl_ht_freq.valueChanged.connect(self._on_params_ui_changed)
        form_ht.addRow("Шаг растра:", self.sl_ht_freq)

        self.sl_ht_angle = SliderSpinRow(0.0, 90.0, 45.0, step=1.0, decimals=0, suffix="°")
        self.sl_ht_angle.valueChanged.connect(self._on_params_ui_changed)
        form_ht.addRow("Угол растра:", self.sl_ht_angle)
        layout.addWidget(self.grp_halftone)

        btn_reset = QPushButton("Сбросить все настройки по умолчанию")
        btn_reset.clicked.connect(self._reset_defaults)
        layout.addWidget(btn_reset)

        layout.addStretch(1)
        return w

    def _build_tab_export(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        grp_fmt = QGroupBox("Формат выходного файла (Растр / Вектор / G-Code)")
        form = QFormLayout(grp_fmt)

        self.cmb_export_fmt = QComboBox()
        for key, (label, _) in EXPORT_FORMATS.items():
            self.cmb_export_fmt.addItem(label, key)
        self.cmb_export_fmt.currentIndexChanged.connect(self._update_export_options_visibility)
        form.addRow("Формат:", self.cmb_export_fmt)

        self.sl_dot_scale = SliderSpinRow(0.20, 1.20, 0.85, step=0.05, decimals=2)
        form.addRow("Диаметр точки SVG:", self.sl_dot_scale)

        self.spin_gcode_feed = QSpinBox()
        self.spin_gcode_feed.setRange(100, 30000)
        self.spin_gcode_feed.setSingleStep(100)
        self.spin_gcode_feed.setValue(3000)
        self.spin_gcode_feed.setSuffix(" мм/мин")
        form.addRow("Скорость (G-Code):", self.spin_gcode_feed)

        self.spin_gcode_power = QSpinBox()
        self.spin_gcode_power.setRange(1, 1000)
        self.spin_gcode_power.setValue(850)
        self.spin_gcode_power.setSuffix(" S (0..1000)")
        form.addRow("Мощность лазера:", self.spin_gcode_power)

        self.spin_gcode_overscan = QDoubleSpinBox()
        self.spin_gcode_overscan.setRange(0.0, 20.0)
        self.spin_gcode_overscan.setSingleStep(0.5)
        self.spin_gcode_overscan.setValue(2.0)
        self.spin_gcode_overscan.setSuffix(" мм")
        form.addRow("Выбег (Overscan):", self.spin_gcode_overscan)

        layout.addWidget(grp_fmt)

        info_lbl = QLabel(
            "• PNG / BMP / TIFF 1-bit содержат точный физический DPI — программы LightBurn, LaserGRBL и RDWorks "
            "автоматически выставят размер в миллиметрах.\n"
            "• Векторные SVG / DXF / PDF строятся в реальных миллиметрах (1:1)."
        )
        info_lbl.setWordWrap(True)
        info_lbl.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(info_lbl)

        btn_do_export = QPushButton("💾 Экспортировать результат...")
        btn_do_export.setMinimumHeight(42)
        btn_do_export.setStyleSheet("font-weight: bold; font-size: 13px;")
        btn_do_export.clicked.connect(self.export_dialog)
        layout.addWidget(btn_do_export)

        layout.addStretch(1)
        self._update_export_options_visibility()
        return w

    # ---------------------- Логика синхронизации и событий ----------------------

    def _update_export_options_visibility(self) -> None:
        fmt = self.cmb_export_fmt.currentData()
        self.sl_dot_scale.setEnabled(fmt == "svg_dots")
        is_gcode = fmt == "gcode_grbl"
        self.spin_gcode_feed.setEnabled(is_gcode)
        self.spin_gcode_power.setEnabled(is_gcode)
        self.spin_gcode_overscan.setEnabled(is_gcode)

    def _reload_profile_combo(self, select_name: Optional[str] = None) -> None:
        self.cmb_profiles.blockSignals(True)
        self.cmb_profiles.clear()
        for name in self.profile_mgr.names():
            self.cmb_profiles.addItem(name)
        if select_name and select_name in self.profile_mgr.names():
            self.cmb_profiles.setCurrentText(select_name)
        self.cmb_profiles.blockSignals(False)

    def _sync_ui_from_params(self) -> None:
        p = self.params
        widgets = [
            self.spin_dpi, self.spin_width_mm, self.spin_height_mm,
            self.chk_keep_aspect, self.cmb_resample, self.chk_flip_h,
            self.chk_flip_v, self.cmb_rotate, self.cmb_gray_mode,
            self.chk_invert, self.cmb_algo, self.chk_serpentine, self.chk_despeckle
        ]
        for w in widgets:
            w.blockSignals(True)

        self.spin_dpi.setValue(p.dpi)
        self.spin_width_mm.setValue(p.width_mm)
        self.spin_height_mm.setValue(p.height_mm)
        self.chk_keep_aspect.setChecked(p.keep_aspect)

        idx_res = self.cmb_resample.findData(p.resample_method)
        if idx_res >= 0:
            self.cmb_resample.setCurrentIndex(idx_res)

        self.chk_flip_h.setChecked(p.flip_h)
        self.chk_flip_v.setChecked(p.flip_v)

        idx_rot = self.cmb_rotate.findData(int(p.rotate_deg) % 360)
        if idx_rot >= 0:
            self.cmb_rotate.setCurrentIndex(idx_rot)

        idx_gm = self.cmb_gray_mode.findData(p.grayscale_mode)
        if idx_gm >= 0:
            self.cmb_gray_mode.setCurrentIndex(idx_gm)

        self.sl_brightness.setValue(p.brightness)
        self.sl_contrast.setValue(p.contrast)
        self.sl_gamma.setValue(p.gamma)
        self.sl_black_pt.setValue(p.black_point)
        self.sl_white_pt.setValue(p.white_point)
        self.sl_shadows.setValue(p.shadows)
        self.sl_highlights.setValue(p.highlights)
        self.chk_invert.setChecked(p.invert)

        self.sl_local_contrast.setValue(p.local_contrast)
        self.sl_denoise.setValue(p.denoise_radius)
        self.sl_sharpen.setValue(p.sharpen_amount)
        self.sl_sharpen_rad.setValue(p.sharpen_radius)

        idx_alg = self.cmb_algo.findData(p.algorithm)
        if idx_alg >= 0:
            self.cmb_algo.setCurrentIndex(idx_alg)

        self.chk_serpentine.setChecked(p.serpentine)
        self.sl_diffusion.setValue(p.diffusion_strength)
        self.sl_bias.setValue(p.threshold_bias)
        self.sl_white_cutoff.setValue(p.white_cutoff)
        self.chk_despeckle.setChecked(p.despeckle_isolated)
        self.sl_ht_freq.setValue(p.halftone_freq)
        self.sl_ht_angle.setValue(p.halftone_angle)

        for w in widgets:
            w.blockSignals(False)

        self._update_geometry_labels()
        self.grp_halftone.setEnabled(p.algorithm == "halftone_dot")

    def _read_params_from_ui(self) -> None:
        p = self.params
        p.dpi = self.spin_dpi.value()
        p.width_mm = self.spin_width_mm.value()
        p.height_mm = self.spin_height_mm.value()
        p.keep_aspect = self.chk_keep_aspect.isChecked()
        p.resample_method = self.cmb_resample.currentData()
        p.flip_h = self.chk_flip_h.isChecked()
        p.flip_v = self.chk_flip_v.isChecked()
        p.rotate_deg = self.cmb_rotate.currentData()

        p.grayscale_mode = self.cmb_gray_mode.currentData()
        p.brightness = self.sl_brightness.value()
        p.contrast = self.sl_contrast.value()
        p.gamma = self.sl_gamma.value()
        p.black_point = int(round(self.sl_black_pt.value()))
        p.white_point = int(round(self.sl_white_pt.value()))
        p.shadows = self.sl_shadows.value()
        p.highlights = self.sl_highlights.value()
        p.invert = self.chk_invert.isChecked()

        p.local_contrast = self.sl_local_contrast.value()
        p.denoise_radius = self.sl_denoise.value()
        p.sharpen_amount = self.sl_sharpen.value()
        p.sharpen_radius = self.sl_sharpen_rad.value()

        p.algorithm = self.cmb_algo.currentData()
        p.serpentine = self.chk_serpentine.isChecked()
        p.diffusion_strength = self.sl_diffusion.value()
        p.threshold_bias = self.sl_bias.value()
        p.white_cutoff = int(round(self.sl_white_cutoff.value()))
        p.despeckle_isolated = self.chk_despeckle.isChecked()
        p.halftone_freq = self.sl_ht_freq.value()
        p.halftone_angle = self.sl_ht_angle.value()

        self.grp_halftone.setEnabled(p.algorithm == "halftone_dot")
        self._update_geometry_labels()

    def _update_geometry_labels(self) -> None:
        dpi = max(1.0, self.spin_dpi.value())
        pitch = 25.4 / dpi
        px_w, px_h = compute_target_pixels(self.spin_width_mm.value(), self.spin_height_mm.value(), dpi)
        self.lbl_dot_pitch.setText(f"Шаг точки: {pitch:.3f} мм")
        self.lbl_pixel_matrix.setText(f"Матрица прожига: {px_w} × {px_h} px ({px_w * px_h / 1e6:.2f} Мп)")

    def _schedule_render(self) -> None:
        self._read_params_from_ui()
        if self.loaded_image is not None:
            self._debounce_timer.start()

    def _dispatch_render(self) -> None:
        if self.loaded_image is None:
            return
        self._request_counter += 1
        self.worker.submit(self._request_counter, self.loaded_image.rgb_array, self.params)

    def _on_render_finished(self, req_id: int, gray_u8: np.ndarray, burn_mask: np.ndarray, elapsed_ms: float) -> None:
        if req_id != self._request_counter:
            return
        self._last_gray = gray_u8
        self._last_burn_mask = burn_mask

        fit = self._fit_next_render
        self._fit_next_render = False
        self.canvas.set_images(gray_u8, burn_mask, self.params.width_mm, self.params.height_mm, fit=fit)

        total_px = burn_mask.size
        burn_dots = int(np.count_nonzero(burn_mask))
        pct = (burn_dots / max(1, total_px)) * 100.0
        self.lbl_dims_info.setText(
            f" {self.params.width_mm:.1f}×{self.params.height_mm:.1f} мм | {burn_mask.shape[1]}×{burn_mask.shape[0]} px @ {self.params.dpi:.0f} DPI "
        )
        self.lbl_dots_info.setText(f" Точек: {burn_dots:,} ({pct:.1f}%) | {elapsed_ms:.0f} мс ".replace(",", " "))

    # ---------------------- Обработчики геометрии и пресетов ----------------------

    def _on_dpi_preset_changed(self) -> None:
        val = self.cmb_dpi_preset.currentData()
        if val:
            self.spin_dpi.setValue(float(val))

    def _on_width_mm_changed(self, new_w: float) -> None:
        if self.chk_keep_aspect.isChecked() and self._aspect_ratio > 0:
            self.spin_height_mm.blockSignals(True)
            self.spin_height_mm.setValue(round(new_w / self._aspect_ratio, 2))
            self.spin_height_mm.blockSignals(False)
        self._schedule_render()

    def _on_height_mm_changed(self, new_h: float) -> None:
        if self.chk_keep_aspect.isChecked() and self._aspect_ratio > 0:
            self.spin_width_mm.blockSignals(True)
            self.spin_width_mm.setValue(round(new_h * self._aspect_ratio, 2))
            self.spin_width_mm.blockSignals(False)
        self._schedule_render()

    def _on_rotate_changed(self) -> None:
        if self.loaded_image is not None:
            h, w = self.loaded_image.rgb_array.shape[:2]
            deg = int(self.cmb_rotate.currentData()) % 360
            if deg in (90, 270):
                self._aspect_ratio = h / max(1, w)
            else:
                self._aspect_ratio = w / max(1, h)
            if self.chk_keep_aspect.isChecked():
                self.spin_height_mm.blockSignals(True)
                self.spin_height_mm.setValue(round(self.spin_width_mm.value() / self._aspect_ratio, 2))
                self.spin_height_mm.blockSignals(False)
        self._schedule_render()

    def _on_geometry_changed(self) -> None:
        self._schedule_render()

    def _on_params_ui_changed(self) -> None:
        self._schedule_render()

    def _on_view_mode_changed(self) -> None:
        self.canvas.set_view_mode(self.cmb_view_mode.currentData())

    def _on_material_changed(self) -> None:
        key = self.cmb_material.currentData()
        self.canvas.set_material(key, self._last_gray, self._last_burn_mask)

    def _on_cursor_moved(self, x_mm: float, y_mm: float) -> None:
        self.lbl_cursor_info.setText(f" X: {x_mm:.2f} мм | Y: {y_mm:.2f} мм ")

    def _on_zoom_changed(self, zoom: float) -> None:
        self.lbl_zoom.setText(f" {zoom * 100:.0f}% ")

    # ---------------------- Управление профилями ----------------------

    def _on_profile_selected(self) -> None:
        name = self.cmb_profiles.currentText()
        if not name:
            return
        loaded_p = self.profile_mgr.get(name)
        cur_w = self.params.width_mm
        cur_h = self.params.height_mm
        self.params = loaded_p
        if self.loaded_image is not None:
            self.params.width_mm = cur_w
            self.params.height_mm = cur_h
        self._sync_ui_from_params()
        self._schedule_render()

    def _save_current_profile(self) -> None:
        name = self.cmb_profiles.currentText()
        if not name:
            return
        self._read_params_from_ui()
        self.profile_mgr.save_profile(name, self.params)
        QMessageBox.information(self, "Профиль сохранён", f"Настройки сохранены в профиль «{name}».")

    def _save_as_new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый профиль", "Введите название профиля:")
        if ok and name.strip():
            self._read_params_from_ui()
            clean = name.strip()
            self.profile_mgr.save_profile(clean, self.params)
            self._reload_profile_combo(select_name=clean)

    def _delete_current_profile(self) -> None:
        name = self.cmb_profiles.currentText()
        if not name:
            return
        reply = QMessageBox.question(
            self,
            "Удаление профиля",
            f"Удалить профиль «{name}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.profile_mgr.delete_profile(name)
            self._reload_profile_combo()
            self._on_profile_selected()

    def _import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт профиля JSON", "", "JSON файлы (*.json)")
        if not path:
            return
        try:
            name = self.profile_mgr.import_single_profile(path)
            self._reload_profile_combo(select_name=name)
            self._on_profile_selected()
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка импорта", str(exc))

    def _export_profile(self) -> None:
        name = self.cmb_profiles.currentText()
        if not name:
            return
        safe_fn = "".join(c if c.isalnum() or c in " _-" else "_" for c in name).strip() + ".json"
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт профиля JSON", safe_fn, "JSON файлы (*.json)")
        if not path:
            return
        try:
            self._read_params_from_ui()
            self.profile_mgr.save_profile(name, self.params)
            self.profile_mgr.export_single_profile(name, path)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка экспорта", str(exc))

    def _reset_defaults(self) -> None:
        cur_w, cur_h = self.params.width_mm, self.params.height_mm
        self.params = ProcessingParams(width_mm=cur_w, height_mm=cur_h)
        self._sync_ui_from_params()
        self._schedule_render()

    # ---------------------- Открытие и экспорт файлов ----------------------

    def open_image_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Открыть изображение", "", FILE_DIALOG_FILTER)
        if path:
            self.load_file(path)

    def load_file(self, path: str) -> None:
        try:
            img = load_image_file(path)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка открытия файла", f"Не удалось загрузить файл:\n{exc}")
            return

        self.loaded_image = img
        h, w = img.rgb_array.shape[:2]
        self._aspect_ratio = w / max(1, h)

        src_dpi = img.dpi[0] if img.dpi[0] > 0 else 300.0
        w_mm = (w / src_dpi) * 25.4
        if w_mm > 600.0 or w_mm < 5.0:
            w_mm = 120.0
        h_mm = w_mm / self._aspect_ratio

        self.params.width_mm = round(w_mm, 2)
        self.params.height_mm = round(h_mm, 2)
        self.params.rotate_deg = 0
        self._sync_ui_from_params()

        self.setWindowTitle(f"LaserDither Studio — {img.filename}")
        self.lbl_file_info.setText(
            f"Файл: {img.filename} [{img.format_name}, {w}×{h} px, {img.original_mode}]"
        )
        self._fit_next_render = True
        self._dispatch_render()

    def export_dialog(self) -> None:
        if self._last_burn_mask is None or self.loaded_image is None:
            QMessageBox.warning(self, "Нет изображения", "Сначала откройте изображение для обработки.")
            return

        fmt_key = self.cmb_export_fmt.currentData()
        fmt_label, ext = EXPORT_FORMATS[fmt_key]
        base_name = os.path.splitext(self.loaded_image.filename)[0] + "_dither" + ext

        save_path, _ = QFileDialog.getSaveFileName(
            self,
            f"Экспорт: {fmt_label}",
            base_name,
            f"{fmt_label} (*{ext});;Все файлы (*.*)",
        )
        if not save_path:
            return

        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            export_result(
                filepath=save_path,
                fmt_key=fmt_key,
                burn_mask=self._last_burn_mask,
                dpi=self.params.dpi,
                dot_scale=self.sl_dot_scale.value(),
                gcode_feed=self.spin_gcode_feed.value(),
                gcode_power=self.spin_gcode_power.value(),
                gcode_overscan=self.spin_gcode_overscan.value(),
            )
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Ошибка экспорта", f"Не удалось сохранить файл:\n{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()

        QMessageBox.information(self, "Экспорт завершён", f"Файл успешно сохранён:\n{save_path}")

    # ---------------------- Drag & Drop и тема ----------------------

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if urls:
            local_path = urls[0].toLocalFile()
            if local_path:
                self.load_file(local_path)

    def _toggle_theme(self) -> None:
        self._dark_theme = not self._dark_theme
        if self._dark_theme:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background-color: #232629; color: #eff0f1; }
                QGroupBox { border: 1px solid #3daee9; border-radius: 4px; margin-top: 8px; padding-top: 8px; }
                QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #3daee9; }
                QPushButton { background-color: #31363b; border: 1px solid #4d545b; padding: 5px 10px; border-radius: 3px; }
                QPushButton:hover { border-color: #3daee9; }
                QComboBox, QSpinBox, QDoubleSpinBox { background-color: #1b1e20; border: 1px solid #4d545b; padding: 3px; }
                QTabWidget::pane { border: 1px solid #4d545b; }
                QTabBar::tab { background: #2b2f33; padding: 6px 10px; }
                QTabBar::tab:selected { background: #3daee9; color: #111; font-weight: bold; }
                """
            )
        else:
            self.setStyleSheet("")
