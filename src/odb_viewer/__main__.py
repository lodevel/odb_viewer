"""Launch the ODB++ Component Viewer.

Usage:
    run.bat                               # via batch script
    run.bat board.tgz                     # open a file directly
    python -m odb_viewer                  # from the odb_viewer directory
    python -m odb_viewer board.tgz
"""

from __future__ import annotations

import logging
import sys
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .error_handling import show_error_box
from .viewer_window import ViewerWindow


def _setup_logging() -> None:
    """Configure logging to console + rotating log file."""
    if getattr(sys, "frozen", False):
        log_file = Path(sys.executable).resolve().parent / "odb_viewer.log"
    else:
        log_file = Path(__file__).resolve().parent.parent.parent / "odb_viewer.log"
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=logging.DEBUG,
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stderr),
            logging.FileHandler(str(log_file), encoding="utf-8"),
        ],
    )


def _install_exception_hook() -> None:
    """Replace the default exception hook so unhandled errors are logged AND shown."""
    logger = logging.getLogger("odb_viewer")

    def hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logger.critical("Unhandled exception:\n%s", tb_text)
        show_error_box("ODB Viewer \u2014 Unhandled Error", tb_text)

    sys.excepthook = hook


def main() -> None:
    _setup_logging()
    _install_exception_hook()
    log = logging.getLogger("odb_viewer")
    log.info("Starting ODB++ Component Viewer")

    app = QApplication(sys.argv)
    odb_path = sys.argv[1] if len(sys.argv) > 1 else None
    window = ViewerWindow(odb_path=odb_path)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
