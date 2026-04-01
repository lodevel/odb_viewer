"""Disk-cached image generation via the ODB image generator library.

Images are generated on-the-fly the first time a component/pin is
selected, then served from a per-ODB-file disk cache on subsequent
requests.  Generation runs in a background ``QThread`` so the UI stays
responsive.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import sys
from pathlib import Path

from PIL import ImageOps
from PySide6.QtCore import QObject, QThread, Signal, Qt

from .error_handling import safe_slot
from .settings import all_cli_params

log = logging.getLogger(__name__)

# Ensure the odb_image_generator package is importable.
_SUBMODULE_DIR = Path(__file__).resolve().parent / "odb_image_generator"
if str(_SUBMODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_SUBMODULE_DIR))

from odb_image_generator.models import Config  # noqa: E402
from odb_image_generator.parsing import OdbArchive  # noqa: E402
from odb_image_generator.rendering import (  # noqa: E402
    RenderContext, Compositor, BoardLayer, CopperLayer,
    DrillLayer, SoldermaskLayer, SilkscreenLayer,
)
from odb_image_generator.export import (  # noqa: E402
    Cropper, draw_cross_center, draw_side_banner,
    generate_404_image, ImageWriter,
)

# Detect frozen (PyInstaller) vs. normal Python
_FROZEN = getattr(sys, "frozen", False)

if _FROZEN:
    _PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    _PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

_APP_CACHE_ROOT = _PROJECT_ROOT / ".cache"


# PNG magic bytes
_PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def _is_valid_png(path: Path) -> bool:
    """Quick sanity check: file exists, non-empty, starts with PNG header."""
    try:
        if not path.exists() or path.stat().st_size < 16:
            return False
        with open(path, "rb") as f:
            return f.read(8) == _PNG_HEADER
    except OSError:
        return False


def _compute_md5(path: Path) -> str:
    """Return the MD5 hex digest of a file."""
    md5 = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(8192), b""):
            md5.update(chunk)
    return md5.hexdigest()


def _image_filename(refdes: str, pin: str | None) -> str:
    """Return the expected PNG filename produced by the CLI."""
    if pin:
        return f"{refdes}_pad{pin}.png"
    return f"{refdes}.png"


class _GenerateWorker(QObject):
    """Worker that runs the ODB CLI in a thread."""

    finished = Signal(str, str)  # zoomed_path, wide_path
    error = Signal(str)

    def __init__(
        self,
        odb_path: Path,
        cache_dir: Path,
        refdes: str,
        pin: str | None,
        params: dict[str, int | float],
    ):
        super().__init__()
        self._odb_path = odb_path
        self._cache_dir = cache_dir
        self._refdes = refdes
        self._pin = pin
        self._params = params

    def run(self) -> None:
        target = f"{self._refdes}:{self._pin}" if self._pin else self._refdes
        p = self._params
        img_size = int(p["img_size"])
        render_size = min(int(p["render_size"]), 8192)  # cap to avoid OOM

        try:
            # ── Parse the archive ONCE ──
            with OdbArchive(str(self._odb_path)) as odb:
                board = odb.parse_board()

                # Determine which side the component is on so we only
                # parse + render the layers we actually need.
                refdes, sep, pad = target.partition(":")
                pad = pad if sep else None

                placement = None
                for pl in board.placements:
                    if pl.refdes == refdes:
                        placement = pl
                        break

                if not placement:
                    self._write_404(img_size, refdes)
                    return

                needed_side = placement.side
                layers = odb.parse_layers(needed_side)
                drill_data = odb.parse_drill()

            # ── Render only the needed face ONCE ──
            ctx = RenderContext(board.bbox_mm, render_size)

            base_config = Config(
                odb_path=str(self._odb_path),
                out_dir="",
                img_size=img_size,
                render_size=render_size,
            )

            comp = (
                Compositor(ctx)
                .add(BoardLayer(base_config.background_color, base_config.outline_color), board)
                .add(CopperLayer(base_config.copper_color), layers.copper)
            )
            if drill_data:
                comp.add(DrillLayer(), drill_data)
            comp.add(
                SoldermaskLayer(base_config.soldermask_color, base_config.soldermask_alpha),
                layers.soldermask,
                outline_pts=board.outline_pts,
            )
            comp.add(SilkscreenLayer(base_config.silkscreen_color), layers.silkscreen)
            face_img = comp.render()

            # Free parsed data that is no longer needed
            del layers, drill_data, comp

            # ── Determine crop centre ──
            center_x, center_y = placement.x_mm, placement.y_mm
            if pad:
                pad_pos = placement.get_pad_position(pad)
                if pad_pos:
                    center_x, center_y = pad_pos

            filename = f"{refdes}_pad{pad}" if pad else refdes

            # ── Crop for zoomed view ──
            self._crop_and_save(
                face_img, ctx, board, placement, center_x, center_y,
                filename, self._cache_dir / "zoomed", img_size,
                p["window_mm_zoomed"], p["cross_arm_mm_zoomed"],
                int(p["cross_thickness_zoomed"]),
            )

            # ── Crop for wide view (reuse same face_img) ──
            try:
                self._crop_and_save(
                    face_img, ctx, board, placement, center_x, center_y,
                    filename, self._cache_dir / "wide", img_size,
                    p["window_mm_wide"], p["cross_arm_mm_wide"],
                    int(p["cross_thickness_wide"]),
                )
            except Exception:
                log.warning("Wide generation failed (non-critical) for %s", target, exc_info=True)

            # Free the large rendered face image
            del face_img

            # Locate generated files
            png_filename = _image_filename(self._refdes, self._pin)
            zoomed = self._find_image(self._cache_dir / "zoomed", png_filename)
            wide = self._find_image(self._cache_dir / "wide", png_filename)

            log.info("Generated — zoomed: %s, wide: %s", zoomed, wide)
            if zoomed:
                self.finished.emit(str(zoomed), str(wide) if wide else "")
            else:
                self.error.emit(f"No zoomed image produced for {target}")

        except Exception as exc:
            log.exception("Unexpected error generating images for %s", target)
            self.error.emit(str(exc))

    def _write_404(self, img_size: int, refdes: str) -> None:
        """Write a 404 placeholder for both view directories."""
        for subdir in ("zoomed", "wide"):
            writer = ImageWriter(str(self._cache_dir / subdir))
            img_404 = generate_404_image(img_size, f"Component {refdes} not found")
            writer.save_image(img_404, f"{refdes}_404", {"error": "component_not_found"})
            writer.write_index()

    def _crop_and_save(
        self,
        face_img,
        ctx: RenderContext,
        board,
        placement,
        center_x: float,
        center_y: float,
        filename: str,
        out_dir: Path,
        img_size: int,
        window_mm: float,
        cross_arm_mm: float,
        cross_thickness_px: int,
    ) -> None:
        """Crop the pre-rendered face image and save to disk."""
        base_config = Config(
            odb_path="",
            out_dir=str(out_dir),
            img_size=img_size,
            window_mm=window_mm,
            cross_arm_mm=cross_arm_mm,
            cross_thickness_px=cross_thickness_px,
        )

        cropper = Cropper(ctx, window_mm, img_size)
        crop = cropper.crop_centered(face_img, center_x, center_y)

        if placement.side == "BOTTOM":
            crop = ImageOps.mirror(crop)

        draw_cross_center(
            crop, placement.side, window_mm,
            base_config.top_marker_color, base_config.bottom_marker_color,
            arm_mm=cross_arm_mm, thickness_px=cross_thickness_px,
        )
        draw_side_banner(crop, placement.side)

        writer = ImageWriter(str(out_dir))
        writer.save_image(crop, filename, {"side": placement.side})
        writer.write_index()
        del crop

    @staticmethod
    def _find_image(base: Path, filename: str) -> Path | None:
        for subdir in [base / "images", base]:
            candidate = subdir / filename
            if candidate.exists():
                return candidate
        return None


class ImageCache(QObject):
    """On-the-fly image generation with disk caching.

    Signals
    -------
    images_ready(zoomed_path, wide_path)
        Emitted when both images are available (wide may be "").
    generation_error(message)
        Emitted when generation fails.
    generation_started()
        Emitted when a background generation begins.
    """

    images_ready = Signal(str, str)
    generation_error = Signal(str)
    generation_started = Signal()

    CACHE_DIR_NAME = ".cache"

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._odb_path: Path | None = None
        self._cache_dir: Path | None = None
        self._thread: QThread | None = None
        self._worker: _GenerateWorker | None = None
        self._generation_id: int = 0  # monotonic counter to ignore stale results
        # Keep refs to (thread, worker) so GC doesn't destroy C++ objects
        # while the thread is still running.
        self._orphaned: list[tuple[QThread, _GenerateWorker]] = []

    # ---- public API ----

    def set_odb_path(self, path: Path) -> None:
        """Set the ODB++ archive and prepare the cache directory."""
        log.info("Setting ODB path: %s", path)
        self._odb_path = path
        checksum = _compute_md5(path)
        log.debug("ODB checksum: %s", checksum)

        # Cache lives under <app_dir>/.cache/<checksum>/
        cache_root = _APP_CACHE_ROOT / checksum

        if cache_root.exists():
            self._cache_dir = cache_root
            return

        cache_root.mkdir(parents=True, exist_ok=True)
        self._cache_dir = cache_root

    def invalidate_cache(self) -> None:
        """Clear the current ODB cache so images are regenerated."""
        if self._cache_dir and self._cache_dir.exists():
            shutil.rmtree(self._cache_dir, ignore_errors=True)
            self._cache_dir.mkdir(parents=True, exist_ok=True)

    def clear_all_cache(self) -> None:
        """Remove the entire app cache directory."""
        if _APP_CACHE_ROOT.exists():
            shutil.rmtree(_APP_CACHE_ROOT, ignore_errors=True)
        if self._odb_path:
            self.set_odb_path(self._odb_path)

    def request_image(self, refdes: str, pin: str | None = None) -> None:  # noqa: D401
        """Request zoomed + wide images for a component (optionally with pin).

        If the images are cached they are emitted immediately via
        ``images_ready``.  Otherwise a background thread is started
        and the signal will fire when generation completes.
        """
        if not self._odb_path or not self._cache_dir:
            self.generation_error.emit("No ODB++ file loaded")
            return

        # Check cache
        filename = _image_filename(refdes, pin)
        zoomed = self._find_cached(self._cache_dir / "zoomed", filename)
        wide = self._find_cached(self._cache_dir / "wide", filename)
        if zoomed:
            log.debug("Cache hit for %s (pin=%s)", refdes, pin)
            # Abandon any running generation so its stale result
            # doesn't overwrite the cached images we're about to show.
            self._abandon_worker()
            self._generation_id += 1
            self.images_ready.emit(str(zoomed), str(wide) if wide else "")
            return

        log.debug("Cache miss for %s (pin=%s) — generating", refdes, pin)
        # Cancel any running generation
        self._abandon_worker()

        # New generation id — callbacks with an older id are discarded
        self._generation_id += 1
        gen_id = self._generation_id

        # Spawn worker thread
        self.generation_started.emit()
        self._thread = QThread()
        self._worker = _GenerateWorker(
            self._odb_path, self._cache_dir, refdes, pin,
            all_cli_params(),
        )
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        # QueuedConnection ensures callbacks run on the MAIN thread,
        # not on the worker thread (avoids "QThread::wait on itself").
        self._worker.finished.connect(
            lambda z, w, gid=gen_id: self._on_finished(z, w, gid),
            Qt.ConnectionType.QueuedConnection,
        )
        self._worker.error.connect(
            lambda m, gid=gen_id: self._on_error(m, gid),
            Qt.ConnectionType.QueuedConnection,
        )
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)
        self._thread.finished.connect(
            lambda: self._reap_orphans(),
            Qt.ConnectionType.QueuedConnection,
        )
        self._thread.start()

    # ---- internals ----

    def _abandon_worker(self) -> None:
        """Detach the current worker/thread without blocking.

        The old thread keeps running until its subprocess finishes, but
        its signals are disconnected so stale results are silently
        ignored via the generation-id check.  We keep references to
        **both** the QThread and the worker in ``_orphaned`` so that
        Python's GC does not destroy the C++ objects while the thread
        is still alive (deleting a QObject from the wrong thread is UB
        in Qt and causes a hard crash / segfault).
        """
        if self._thread is not None:
            log.debug("Abandoning running worker (thread alive: %s)", self._thread.isRunning())
            # Disconnect everything we connected
            try:
                self._thread.started.disconnect()
            except RuntimeError:
                pass
            if self._worker is not None:
                try:
                    self._worker.finished.disconnect()
                    self._worker.error.disconnect()
                except RuntimeError:
                    pass
            # Park old thread + worker so they stay alive
            if self._thread.isRunning():
                # Ask the thread to quit once its current work finishes
                self._thread.quit()
                self._thread.finished.connect(lambda: self._reap_orphans())
                self._orphaned.append((self._thread, self._worker))
            else:
                # Thread already finished — schedule safe cleanup
                if self._worker is not None:
                    self._worker.deleteLater()
                self._thread.deleteLater()
        self._thread = None
        self._worker = None

    def _reap_orphans(self) -> None:
        """Remove finished threads from the orphan list, cleaning up safely."""
        still_alive = []
        for thread, worker in self._orphaned:
            if thread.isRunning():
                still_alive.append((thread, worker))
            else:
                # Safe to clean up — use deleteLater so Qt deletes on the
                # correct thread (avoids cross-thread QObject destruction).
                if worker is not None:
                    worker.deleteLater()
                thread.deleteLater()
        self._orphaned = still_alive

    @safe_slot
    def _on_finished(self, zoomed: str, wide: str, gen_id: int) -> None:
        if gen_id != self._generation_id:
            log.debug("Ignoring stale result (gen_id %d, current %d)", gen_id, self._generation_id)
            return
        self.images_ready.emit(zoomed, wide)
        self._cleanup_thread()

    @safe_slot
    def _on_error(self, msg: str, gen_id: int) -> None:
        if gen_id != self._generation_id:
            log.debug("Ignoring stale error (gen_id %d, current %d)", gen_id, self._generation_id)
            return
        self.generation_error.emit(msg)
        self._cleanup_thread()

    def _cleanup_thread(self) -> None:
        """Clean up the current thread/worker after completion.

        NOTE: Do NOT call thread.wait() here — the thread stops itself
        via the worker.finished/error → thread.quit connection.
        Calling wait() from a QueuedConnection callback while the
        thread is still finishing causes 'QThread::wait on itself'.
        """
        if self._thread:
            if not self._thread.isFinished():
                self._thread.quit()
            if self._worker is not None:
                self._worker.deleteLater()
            self._thread.deleteLater()
        self._thread = None
        self._worker = None

    @staticmethod
    def _find_cached(base: Path, filename: str) -> Path | None:
        for subdir in [base / "images", base]:
            candidate = subdir / filename
            if candidate.exists():
                if _is_valid_png(candidate):
                    return candidate
                # Corrupt/truncated — remove so it gets regenerated
                log.warning("Removing corrupt cached file: %s", candidate)
                candidate.unlink(missing_ok=True)
        return None
