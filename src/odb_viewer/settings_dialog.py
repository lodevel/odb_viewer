"""Settings dialog — edit ODB image generator CLI parameters."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .settings import CLI_PARAMS, get_cli_param, set_cli_param


class SettingsDialog(QDialog):
    """Modal dialog that exposes every CLI parameter as a spin-box."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Settings — Image Generation")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self._editors: dict[str, QSpinBox | QDoubleSpinBox] = {}

        # render_size is memory-critical: each pixel = 4 bytes RGBA,
        # so 8192 → 256 MB per layer image.  Cap to keep usage sane.
        _MAX_RENDER_SIZE = 8192

        for key, (label, default, typ) in CLI_PARAMS.items():
            current = get_cli_param(key)
            if typ is int:
                spin = QSpinBox()
                upper = _MAX_RENDER_SIZE if key == "render_size" else 99999
                spin.setRange(0, upper)
                spin.setValue(int(current))
            else:
                spin = QDoubleSpinBox()
                spin.setRange(0.0, 99999.0)
                spin.setDecimals(1)
                spin.setSingleStep(0.5)
                spin.setValue(float(current))
            form.addRow(label, spin)
            self._editors[key] = spin

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults,
        )
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            self._restore_defaults
        )
        layout.addWidget(buttons)

    def _save_and_accept(self) -> None:
        for key, editor in self._editors.items():
            set_cli_param(key, editor.value())
        self.accept()

    def _restore_defaults(self) -> None:
        for key, (label, default, typ) in CLI_PARAMS.items():
            editor = self._editors[key]
            if isinstance(editor, QSpinBox):
                editor.setValue(int(default))
            else:
                editor.setValue(float(default))
