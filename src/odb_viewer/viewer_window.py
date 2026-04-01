"""Main viewer window — component list on the left, images on the right."""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger(__name__)

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QPixmap, QShortcut, QKeySequence, QTransform
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .error_handling import safe_slot
from .image_cache import ImageCache
from .odb_parser import (
    get_component_list,
    get_pins_for_component,
    get_side_for_component,
    load_components,
)
from .settings import add_recent_file, clear_recent_files, recent_files
from .settings_dialog import SettingsDialog


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _natural_sort_key(text: str) -> list:
    parts: list = []
    for m in re.finditer(r"(\d+)|(\D+)", text):
        if m.group(1):
            parts.append(("", int(m.group(1))))
        else:
            parts.append((m.group(2), 0))
    return parts


# ---------------------------------------------------------------------------
# Full-screen image popup (click / Escape to close)
# ---------------------------------------------------------------------------

class _ImagePopup(QDialog):
    """Shows one image at maximum size.  Click or press Escape to close."""

    def __init__(self, pixmap: QPixmap, title: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title or "Image")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._label = _ClickableImage()
        self._label.clicked.connect(self.close)
        layout.addWidget(self._label)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)

        # Scale to 90 % of screen
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            max_w = int(avail.width() * 0.9)
            max_h = int(avail.height() * 0.9)
        else:
            max_w, max_h = 1200, 900

        self._label.set_image(pixmap)
        # size to image, capped at 90% of screen
        img_size = pixmap.size()
        target_w = min(img_size.width(), max_w)
        target_h = min(img_size.height(), max_h)
        self.resize(target_w, target_h)


# ---------------------------------------------------------------------------
# Clickable image label
# ---------------------------------------------------------------------------

class _ClickableImage(QLabel):
    """A QLabel that emits *clicked* when the user presses on it."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._full_pixmap: QPixmap | None = None

    def set_image(self, pixmap: QPixmap) -> None:
        self._full_pixmap = pixmap
        self._update_display()

    def clear_image(self) -> None:
        self._full_pixmap = None
        self.clear()

    def full_pixmap(self) -> QPixmap | None:
        return self._full_pixmap

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_display()

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()
        super().mousePressEvent(event)

    def set_rotation(self, angle: int) -> None:
        """Set the rotation angle (0, 90, 180, 270) and redraw."""
        self._rotation = angle % 360
        self._update_display()

    def rotation(self) -> int:
        return getattr(self, "_rotation", 0)

    def _update_display(self) -> None:
        if not self._full_pixmap or self._full_pixmap.isNull():
            return
        pm = self._full_pixmap
        rot = getattr(self, "_rotation", 0)
        if rot:
            pm = pm.transformed(QTransform().rotate(rot), Qt.TransformationMode.SmoothTransformation)
        w = max(self.width() - 4, 64)
        h = max(self.height() - 4, 64)
        scaled = pm.scaled(
            w, h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setPixmap(scaled)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class ViewerWindow(QMainWindow):
    """ODB++ Component Viewer main window."""

    _SETTINGS_KEY = "OdbViewer"

    def __init__(self, odb_path: str | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("ODB++ Component Viewer")
        self.resize(1200, 750)

        self._components: list[dict] = []
        self._cache = ImageCache(self)
        self._current_refdes: str | None = None
        self._rotation: int = 0
        self._pending_request: tuple[str, str | None] | None = None

        self._build_menus()
        self._build_ui()
        self._connect_signals()

        if odb_path:
            self._open_file(Path(odb_path))

    # -------------------------------------------------------------- menus
    def _build_menus(self) -> None:
        menubar = self.menuBar()

        # ── File ──
        file_menu = menubar.addMenu("&File")

        open_action = QAction("&Open ODB++ File\u2026", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._on_open)
        file_menu.addAction(open_action)

        self._recent_menu = QMenu("Recent Files", self)
        file_menu.addMenu(self._recent_menu)
        self._rebuild_recent_menu()

        file_menu.addSeparator()

        clear_cache_action = QAction("Clear Image Cache", self)
        clear_cache_action.triggered.connect(self._on_clear_cache)
        file_menu.addAction(clear_cache_action)

        file_menu.addSeparator()

        exit_action = QAction("E&xit", self)
        exit_action.setShortcut(QKeySequence.StandardKey.Quit)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        # ── Settings ──
        settings_menu = menubar.addMenu("&Settings")
        prefs_action = QAction("Image Generation\u2026", self)
        prefs_action.triggered.connect(self._on_settings)
        settings_menu.addAction(prefs_action)

    def _rebuild_recent_menu(self) -> None:
        self._recent_menu.clear()
        files = recent_files()
        if not files:
            no_action = self._recent_menu.addAction("(no recent files)")
            no_action.setEnabled(False)
            return
        for filepath in files:
            p = Path(filepath)
            action = self._recent_menu.addAction(p.name)
            action.setToolTip(str(p))
            action.triggered.connect(
                lambda checked=False, fp=filepath: self._open_file(Path(fp))
            )
        self._recent_menu.addSeparator()
        clear_action = self._recent_menu.addAction("Clear Recent")
        clear_action.triggered.connect(self._on_clear_recent)

    @safe_slot
    def _on_clear_recent(self) -> None:
        clear_recent_files()
        self._rebuild_recent_menu()

    @safe_slot
    def _on_settings(self) -> None:
        dlg = SettingsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            # Settings changed — flush the cache so new params take effect
            self._cache.invalidate_cache()
            if self._current_refdes:
                self._request_images()

    @safe_slot
    def _on_clear_cache(self) -> None:
        self._cache.clear_all_cache()
        self._status.setText("Cache cleared.")
        if self._current_refdes:
            self._request_images()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        # ---- central splitter ----
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.setCentralWidget(splitter)

        # -- Left panel: search + component list + pin selector --
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(4, 4, 4, 4)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Filter components…")
        self._search.setClearButtonEnabled(True)
        left_layout.addWidget(self._search)

        self._comp_list = QListWidget()
        left_layout.addWidget(self._comp_list, 2)

        # Component info label
        self._info_label = QLabel()
        self._info_label.setStyleSheet("color: gray; font-style: italic;")
        left_layout.addWidget(self._info_label)

        # Pin list (below component list)
        pin_label = QLabel("Pins:")
        pin_label.setStyleSheet("font-weight: bold; color: gray; margin-top: 4px;")
        left_layout.addWidget(pin_label)

        self._pin_search = QLineEdit()
        self._pin_search.setPlaceholderText("Filter pins\u2026")
        self._pin_search.setClearButtonEnabled(True)
        left_layout.addWidget(self._pin_search)

        self._pin_list = QListWidget()
        left_layout.addWidget(self._pin_list, 1)

        splitter.addWidget(left)

        # -- Right panel: images --
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(4, 4, 4, 4)

        # Images (side-by-side)
        img_splitter = QSplitter(Qt.Orientation.Horizontal)

        # Wide (left)
        wide_box = QWidget()
        wide_layout = QVBoxLayout(wide_box)
        wide_layout.setContentsMargins(0, 0, 0, 0)
        wide_title = QLabel("Wide View")
        wide_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        wide_title.setStyleSheet("font-weight: bold; color: gray;")
        wide_layout.addWidget(wide_title)
        self._wide_img = _ClickableImage()
        self._wide_img.setMinimumSize(200, 200)
        self._wide_img.setStyleSheet("border: 1px solid #555; background: #1e1e1e;")
        wide_layout.addWidget(self._wide_img, 1)
        img_splitter.addWidget(wide_box)

        # Zoomed (right)
        zoomed_box = QWidget()
        zoomed_layout = QVBoxLayout(zoomed_box)
        zoomed_layout.setContentsMargins(0, 0, 0, 0)
        zoomed_title = QLabel("Zoomed View")
        zoomed_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoomed_title.setStyleSheet("font-weight: bold; color: gray;")
        zoomed_layout.addWidget(zoomed_title)
        self._zoomed_img = _ClickableImage()
        self._zoomed_img.setMinimumSize(200, 200)
        self._zoomed_img.setStyleSheet("border: 1px solid #555; background: #1e1e1e;")
        zoomed_layout.addWidget(self._zoomed_img, 1)
        img_splitter.addWidget(zoomed_box)

        right_layout.addWidget(img_splitter, 1)

        # Rotation controls
        rot_row = QHBoxLayout()
        rot_row.addStretch()
        self._rot_label = QLabel("0\u00b0")
        self._rot_label.setStyleSheet("color: gray;")
        btn_ccw = QPushButton("\u21b6 Rotate Left")
        btn_cw = QPushButton("Rotate Right \u21b7")
        btn_ccw.setFixedWidth(110)
        btn_cw.setFixedWidth(110)
        btn_ccw.clicked.connect(self._on_rotate_ccw)
        btn_cw.clicked.connect(self._on_rotate_cw)
        rot_row.addWidget(btn_ccw)
        rot_row.addWidget(self._rot_label)
        rot_row.addWidget(btn_cw)
        rot_row.addStretch()
        right_layout.addLayout(rot_row)

        # Status label (loading / error)
        self._status = QLabel()
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setStyleSheet("color: orange;")
        right_layout.addWidget(self._status)

        splitter.addWidget(right)

        # Stretch factors (1 : 3)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        left.setMinimumWidth(180)

    # -------------------------------------------------------------- signals
    def _connect_signals(self) -> None:
        self._search.textChanged.connect(self._on_search)
        self._comp_list.currentTextChanged.connect(self._on_component_selected)
        self._pin_list.currentTextChanged.connect(self._on_pin_changed)
        self._pin_search.textChanged.connect(self._on_pin_search)
        self._cache.images_ready.connect(self._on_images_ready)
        self._cache.generation_error.connect(self._on_generation_error)
        self._cache.generation_started.connect(self._on_generation_started)
        self._zoomed_img.clicked.connect(lambda: self._popup(self._zoomed_img, "Zoomed"))
        self._wide_img.clicked.connect(lambda: self._popup(self._wide_img, "Wide"))

    # -------------------------------------------------------------- actions
    @safe_slot
    def _on_open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open ODB++ archive", "", "ODB++ archives (*.tgz);;All files (*)"
        )
        if path:
            self._open_file(Path(path))

    def _open_file(self, path: Path) -> None:
        self.setWindowTitle(f"ODB++ Component Viewer — {path.name}")
        self._status.setText("Loading components…")
        QApplication.processEvents()

        try:
            self._components = load_components(path)
        except Exception as exc:
            log.exception("Failed to load components from %s", path)
            self._status.setText(f"Error: {exc}")
            return

        self._cache.set_odb_path(path)
        add_recent_file(path)
        self._rebuild_recent_menu()
        self._populate_list()
        self._status.clear()

    # ------------------------------------------------------------- list
    def _populate_list(self, filter_text: str = "") -> None:
        self._comp_list.blockSignals(True)
        self._comp_list.clear()
        ft = filter_text.strip().upper()
        for refdes in get_component_list(self._components):
            if ft and ft not in refdes.upper():
                continue
            self._comp_list.addItem(refdes)
        self._comp_list.blockSignals(False)

        # Auto-select first item
        if self._comp_list.count():
            self._comp_list.setCurrentRow(0)

    @safe_slot
    def _on_search(self, text: str) -> None:
        self._populate_list(text)

    # --------------------------------------------------------- selection
    @safe_slot
    def _on_component_selected(self, refdes: str) -> None:
        if not refdes:
            return
        self._current_refdes = refdes

        # Update info
        side = get_side_for_component(self._components, refdes)
        self._info_label.setText(f"{refdes}  —  {side}")

        # Populate pins
        self._current_pins = get_pins_for_component(self._components, refdes)
        self._pin_search.clear()
        self._populate_pin_list()

        self._request_images()

    @safe_slot
    def _on_pin_changed(self, pin_text: str) -> None:
        if self._current_refdes and pin_text:
            self._request_images()

    @safe_slot
    def _on_pin_search(self, text: str) -> None:
        self._populate_pin_list(text)

    def _populate_pin_list(self, filter_text: str = "") -> None:
        self._pin_list.blockSignals(True)
        self._pin_list.clear()
        self._pin_list.addItem("All")
        ft = filter_text.strip().upper()
        for p in getattr(self, "_current_pins", []):
            if ft and ft not in p.upper():
                continue
            self._pin_list.addItem(p)
        self._pin_list.setCurrentRow(0)
        self._pin_list.blockSignals(False)

    def _request_images(self) -> None:
        refdes = self._current_refdes
        if not refdes:
            return
        item = self._pin_list.currentItem()
        pin_text = item.text() if item else "All"
        pin = None if pin_text == "All" else pin_text
        self._pending_request = (refdes, pin)
        self._cache.request_image(refdes, pin)

    # ---------------------------------------------------------- rotation
    @safe_slot
    def _on_rotate_cw(self) -> None:
        self._rotation = (self._rotation + 90) % 360
        self._apply_rotation()

    @safe_slot
    def _on_rotate_ccw(self) -> None:
        self._rotation = (self._rotation - 90) % 360
        self._apply_rotation()

    def _apply_rotation(self) -> None:
        self._rot_label.setText(f"{self._rotation}\u00b0")
        self._zoomed_img.set_rotation(self._rotation)
        self._wide_img.set_rotation(self._rotation)

    # ------------------------------------------------------------ images
    @safe_slot
    def _on_generation_started(self) -> None:
        self._status.setText("Generating images…")
        self._zoomed_img.clear_image()
        self._wide_img.clear_image()

    @safe_slot
    def _on_images_ready(self, zoomed_path: str, wide_path: str) -> None:
        self._status.clear()
        zoomed_px = QPixmap(zoomed_path)
        if not zoomed_px.isNull():
            self._zoomed_img.set_image(zoomed_px)
        else:
            self._zoomed_img.clear_image()
        if wide_path:
            wide_px = QPixmap(wide_path)
            if not wide_px.isNull():
                self._wide_img.set_image(wide_px)
            else:
                self._wide_img.clear_image()
        else:
            self._wide_img.clear_image()

    @safe_slot
    def _on_generation_error(self, msg: str) -> None:
        log.error("Image generation error: %s", msg)
        self._status.setText(f"⚠ {msg}")

    def _popup(self, img_widget: _ClickableImage, label: str) -> None:
        px = img_widget.full_pixmap()
        if not px or px.isNull():
            return
        # Apply current rotation to the popup image
        if self._rotation:
            px = px.transformed(QTransform().rotate(self._rotation), Qt.TransformationMode.SmoothTransformation)
        title = f"{label} — {self._current_refdes or ''}"
        dlg = _ImagePopup(px, title, self)
        dlg.exec()
