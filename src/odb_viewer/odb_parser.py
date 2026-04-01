"""Component/pin extraction from ODB++ archives.

Directly imports the odb_image_generator parsing library — no
subprocess calls, so it works in both dev and frozen (PyInstaller)
environments.
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Ensure the odb_image_generator package is importable.
_SUBMODULE_DIR = Path(__file__).resolve().parent / "odb_image_generator"
if str(_SUBMODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_SUBMODULE_DIR))

from odb_image_generator.parsing import OdbArchive  # noqa: E402


def _natural_sort_key(text: str) -> list:
    parts: list = []
    for match in re.finditer(r"(\d+)|(\D+)", text):
        if match.group(1):
            parts.append(("", int(match.group(1))))
        else:
            parts.append((match.group(2), 0))
    return parts


def load_components(odb_tgz_path: str | Path) -> list[dict[str, Any]]:
    """Parse an ODB++ archive and return the component list.

    Each entry is a dict with keys ``refdes``, ``side``, and
    ``pins`` (a list of pin-name strings).
    """
    log.info("Loading components from %s", odb_tgz_path)
    with OdbArchive(odb_tgz_path) as odb:
        board = odb.parse_board()

    components = []
    for placement in board.placements:
        pin_names = sorted(
            [pin.name for pin in placement.pins],
            key=_natural_sort_key,
        )
        components.append({
            "refdes": placement.refdes,
            "side": placement.side,
            "pins": pin_names,
        })
    components.sort(key=lambda c: _natural_sort_key(c["refdes"]))
    log.info("Loaded %d components", len(components))
    return components


def get_component_list(components: list[dict[str, Any]]) -> list[str]:
    """Return a sorted list of unique refdes strings."""
    return [c["refdes"] for c in components]


def get_pins_for_component(
    components: list[dict[str, Any]], refdes: str
) -> list[str]:
    """Return the list of pin names for *refdes*."""
    for c in components:
        if c["refdes"] == refdes:
            return c["pins"]
    return []


def get_side_for_component(
    components: list[dict[str, Any]], refdes: str
) -> str:
    """Return the board side (TOP/BOTTOM) for *refdes*."""
    for c in components:
        if c["refdes"] == refdes:
            return c["side"]
    return ""
