"""Centralised error handling — error dialog + slot guard decorator."""

from __future__ import annotations

import functools
import logging
import traceback

from PySide6.QtWidgets import QApplication, QMessageBox


def show_error_box(title: str, text: str) -> None:
    """Show a QMessageBox if a QApplication instance exists."""
    app = QApplication.instance()
    if app is not None:
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(title)
        box.setText(text[:500])
        box.setDetailedText(text)
        box.exec()


def safe_slot(func):
    """Decorator for Qt slots — catches exceptions and shows an error dialog."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception:
            tb_text = traceback.format_exc()
            logging.getLogger("odb_viewer").error(
                "Exception in slot %s:\n%s", func.__qualname__, tb_text,
            )
            show_error_box(
                f"Error in {func.__qualname__}", tb_text,
            )
    return wrapper
