"""Persistent application settings backed by QSettings."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

_ORG = "OdbViewer"
_APP = "OdbComponentViewer"

# Maximum number of entries in the recent-files list.
MAX_RECENT_FILES = 10


def _qs() -> QSettings:
    return QSettings(_ORG, _APP)


# ── Recent files ──────────────────────────────────────────────────────────

def recent_files() -> list[str]:
    """Return the list of recently opened file paths (most recent first)."""
    s = _qs()
    return s.value("recent_files", [], type=list)  # type: ignore[arg-type]


def add_recent_file(path: str | Path) -> None:
    """Push *path* to the top of the recent-files list."""
    p = str(Path(path).resolve())
    files = recent_files()
    if p in files:
        files.remove(p)
    files.insert(0, p)
    files = files[:MAX_RECENT_FILES]
    s = _qs()
    s.setValue("recent_files", files)


def clear_recent_files() -> None:
    s = _qs()
    s.setValue("recent_files", [])


# ── CLI / generation parameters ───────────────────────────────────────────

# Keys and their (default, type) — used for both reading and the dialog.
CLI_PARAMS: dict[str, tuple[str, object, type]] = {
    #  key                   (label,                          default,  type)
    "img_size":              ("Output image size (px)",        1024,     int),
    "render_size":           ("Internal render size (px)",     4096,     int),
    "window_mm_zoomed":      ("Zoomed crop window (mm)",       40.0,     float),
    "window_mm_wide":        ("Wide crop window (mm)",         300.0,    float),
    "cross_arm_mm_zoomed":   ("Zoomed crosshair arm (mm)",     3.0,      float),
    "cross_thickness_zoomed":("Zoomed crosshair thickness (px)", 6,      int),
    "cross_arm_mm_wide":     ("Wide crosshair arm (mm)",       6.0,      float),
    "cross_thickness_wide":  ("Wide crosshair thickness (px)", 12,       int),
    "max_workers":           ("Max parallel workers (0=auto)", 0,        int),
    "batch_size":            ("Components per batch",          50,       int),
}


def get_cli_param(key: str) -> int | float:
    """Return the current value for a CLI parameter."""
    label, default, typ = CLI_PARAMS[key]
    s = _qs()
    return s.value(f"cli/{key}", default, type=typ)  # type: ignore[arg-type]


def set_cli_param(key: str, value: int | float) -> None:
    s = _qs()
    s.setValue(f"cli/{key}", value)


def all_cli_params() -> dict[str, int | float]:
    """Return all CLI parameters as a dict."""
    return {k: get_cli_param(k) for k in CLI_PARAMS}
