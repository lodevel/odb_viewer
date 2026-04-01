#!/usr/bin/env python3
"""List all components and their pins from an ODB++ archive as JSON.

Invoked via subprocess.  Adds the ``odb_image_generator`` submodule
directory to ``sys.path`` so the package is importable without installing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Make the odb_image_generator package importable.
# Submodule lives at <odb_viewer>/odb_image_generator/ and the Python
# package is at <odb_viewer>/odb_image_generator/odb_image_generator/.
_SUBMODULE_DIR = Path(__file__).resolve().parent / "odb_image_generator"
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


def main() -> None:
    ap = argparse.ArgumentParser(description="List components from ODB++ archive")
    ap.add_argument("--odb-tgz", required=True, help="Path to ODB++ .tgz archive")
    args = ap.parse_args()

    with OdbArchive(args.odb_tgz) as odb:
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
    json.dump(components, sys.stdout, indent=None)


if __name__ == "__main__":
    main()
