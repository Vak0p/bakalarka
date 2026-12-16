from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from backend.map_builder import LOADING, MATCHING, MapBuilder
from backend.matchers import Matcher
from backend.stitching import TrimSelection, save_map
from backend.video import VideoInfo
from frontend.qt_utils import ndarray_to_pixmap

TICK_MS = 100
NO_MAP_TEXT = "No map yet. Trim a video and press Continue to Stitching."
BUILDING_TEXT = "The map will appear here as soon as the first frames are matched."


class OutputPageController(QObject):
    def __init__(self, window, ui):
        super().__init__(window)
        self._window = window
        self._ui = ui
        self._builder: MapBuilder | None = None
        self._matcher: Matcher | None = None
        self._selection: TrimSelection | None = None
        self._preview = None
        self._saved_to: Path | None = None

        ui.map_view.installEventFilter(self)
        ui.save_map_button.clicked.connect(self._save)
        ui.pause_stitching_button.clicked.connect(self._toggle_pause)
        ui.cancel_stitching_button.clicked.connect(self._cancel)

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

        self.clear()

    def start(self, selection: TrimSelection):
        builder = self._builder
        if builder is not None and selection == self._selection and builder.error is None:
            return
        self._stop_builder()
        self._selection = selection
        self._preview = None
        self._builder = MapBuilder(selection, self._matcher)
        self._builder.start()

        self._ui.map_view.setText(BUILDING_TEXT)
        self._ui.save_map_button.setEnabled(False)
        self._show_controls(running=True)
        self._tick()
        self._timer.start()

    def set_video(self, info: VideoInfo):
        if self._selection is not None and self._selection.path != info.path:
            self.clear()

    @Slot()
    def clear(self):
        self._stop_builder()
        self._selection = None
        self._preview = None
        self._ui.map_view.setText(NO_MAP_TEXT)
        self._ui.stitch_progress_bar.setRange(0, 1)
        self._ui.stitch_progress_bar.setValue(0)
        self._ui.stitch_status_label.setText("Waiting")
        self._ui.save_map_button.setEnabled(False)
        self._show_controls(running=False)

    def shutdown(self):
        builder = self._builder
        self._stop_builder()
        if builder is not None:
            builder.join(timeout=1)

    def eventFilter(self, watched, event):
        if watched is self._ui.map_view and event.type() == QEvent.Type.Resize:
            self._render()
        return super().eventFilter(watched, event)

    def _tick(self):
        builder = self._builder
        if builder is None:
            self._timer.stop()
            return
        if builder.matcher is not None:
            self._matcher = builder.matcher

        bar = self._ui.stitch_progress_bar
        if builder.stage == LOADING:
            bar.setRange(0, 0)
            self._ui.stitch_status_label.setText(f"Loading {builder.matcher_name} model...")
        elif builder.stage == MATCHING:
            bar.setRange(0, builder.total)
            bar.setValue(builder.done)
            if builder.paused:
                text = f"Paused at frame {builder.done} / {builder.total}"
                if self._saved_to is not None:
                    text += f", partial map saved to {self._saved_to}"
            else:
                text = f"{builder.stage} {builder.done} / {builder.total}"
            self._ui.stitch_status_label.setText(text)
            self._ui.save_map_button.setEnabled(builder.partial_image is not None)

        if builder.preview is not None and builder.preview is not self._preview:
            self._preview = builder.preview
            self._render()

        if not builder.is_alive():
            self._timer.stop()
            self._finish(builder)

    def _toggle_pause(self):
        builder = self._builder
        if builder is None:
            return
        if builder.paused:
            builder.resume()
            self._saved_to = None
        else:
            builder.pause()
        self._show_controls(running=True, paused=builder.paused)
        self._tick()

    def _cancel(self):
        self.clear()
        self._ui.stitch_status_label.setText("Stitching cancelled")

    def _show_controls(self, running: bool, paused: bool = False):
        self._ui.pause_stitching_button.setVisible(running)
        self._ui.pause_stitching_button.setText("Resume" if paused else "Pause")
        self._ui.cancel_stitching_button.setVisible(running and paused)

    def _finish(self, builder: MapBuilder):
        self._show_controls(running=False)
        bar = self._ui.stitch_progress_bar
        bar.setRange(0, 1)
        if builder.error is not None:
            bar.setValue(0)
            self._ui.map_view.setText(NO_MAP_TEXT)
            self._ui.stitch_status_label.setText(f"Stitching failed: {builder.error}")
            return
        bar.setValue(1)
        height, width = builder.image.shape[:2]
        self._ui.stitch_status_label.setText(
            f"Done: {builder.placed} of {builder.total} frames placed, "
            f"map {width} x {height} px")
        self._ui.save_map_button.setEnabled(True)

    def _render(self):
        if self._preview is None:
            return
        view = self._ui.map_view
        pixmap = ndarray_to_pixmap(self._preview).scaled(
            view.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        view.setPixmap(pixmap)

    def _save(self):
        builder = self._builder
        if builder is None:
            return
        partial = builder.image is None
        image = builder.partial_image if partial else builder.image
        if image is None:
            return
        video = self._selection.path
        ending = "_map_partial" if partial else "_map"
        suggested = str(video.with_name(f"{video.stem}{ending}.png"))
        name, _ = QFileDialog.getSaveFileName(
            self._window, "Save map", suggested, "PNG image (*.png);;JPEG image (*.jpg)")
        if not name:
            return
        path = Path(name)
        if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            path = path.with_suffix(".png")

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            save_map(path, image)
        except (OSError, ValueError) as error:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self._window, "Cannot save map", str(error))
            return
        QApplication.restoreOverrideCursor()
        if partial:
            self._saved_to = path
            self._tick()
        else:
            self._ui.stitch_status_label.setText(f"Map saved to {path}")

    def _stop_builder(self):
        if self._builder is not None:
            self._builder.stop()
            self._builder = None
        self._saved_to = None
        self._timer.stop()
