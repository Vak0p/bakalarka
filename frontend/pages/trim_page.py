from __future__ import annotations

import math
import queue

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QSize, Qt, QTimer, Slot

from backend.frame_cache import FrameCache
from backend.frame_loaders import (END_OF_VIDEO, QUEUE_SIZE, PlaybackReader, WindowLoader,
                                   ZonePreloader, trim_zones)
from backend.stitching import TrimSelection
from backend.video import VideoInfo
from frontend.qt_utils import make_media_icon, ndarray_to_pixmap

TICK_MS = 10
LOADED_REFRESH_TICKS = 25
MAX_PLAYBACK_LAG = 2
NO_VIDEO_TEXT = "No video loaded. Upload a video on the first page."
LOADING_TEXT = "Loading frame..."


def _format_time(seconds: float) -> str:
    centis = round(seconds * 100)
    minutes, centis = divmod(centis, 6000)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{centis / 100:05.2f}"
    return f"{minutes}:{centis / 100:05.2f}"


class TrimPageController(QObject):
    def __init__(self, window, ui):
        super().__init__(window)
        self._ui = ui
        self._info: VideoInfo | None = None
        self._cache: FrameCache | None = None
        self._preloader: ZonePreloader | None = None
        self._window_loader: WindowLoader | None = None
        self._reader: PlaybackReader | None = None
        self._frames: queue.Queue | None = None
        self._held = None
        self._image = None
        self._wanted: int | None = None
        self._current = 0
        self._start = 0
        self._end = 0
        self._ticks = 0
        self._play_origin = 0
        self._clock = QElapsedTimer()
        self._play_icon = make_media_icon("play")
        self._pause_icon = make_media_icon("pause")

        for button, icon in ((ui.prev_frame_button, make_media_icon("prev")),
                             (ui.trim_play_button, self._play_icon),
                             (ui.next_frame_button, make_media_icon("next"))):
            button.setText("")
            button.setIcon(icon)
            button.setIconSize(QSize(16, 16))
        for spin in (ui.start_spin, ui.end_spin):
            spin.setDecimals(2)
            spin.setKeyboardTracking(False)
        ui.trim_viewer.installEventFilter(self)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

        ui.trim_play_button.clicked.connect(self._toggle_playback)
        ui.prev_frame_button.clicked.connect(lambda: self._go_to(self._neighbour(-1)))
        ui.next_frame_button.clicked.connect(lambda: self._go_to(self._neighbour(1)))
        ui.timeline.seek_requested.connect(self._go_to)
        ui.timeline.start_changed.connect(self._on_start_changed)
        ui.timeline.end_changed.connect(self._on_end_changed)
        ui.set_start_button.clicked.connect(lambda: self._set_range(self._current, self._end))
        ui.set_end_button.clicked.connect(lambda: self._set_range(self._start, self._current))
        ui.start_spin.valueChanged.connect(
            lambda seconds: self._on_start_changed(self._frame_at(seconds)))
        ui.end_spin.valueChanged.connect(
            lambda seconds: self._on_end_changed(self._frame_at(seconds)))
        ui.step_spin.valueChanged.connect(self._on_step_changed)
        ui.sampled_preview_check.toggled.connect(self._restart_playback)

        self.clear()

    def set_video(self, info: VideoInfo, thumbnails=()):
        if info == self._info:
            if thumbnails:
                self._ui.timeline.set_thumbnails(thumbnails)
            return
        self._stop_workers()
        self._info = info
        count = info.frame_count
        self._cache = FrameCache()
        self._preloader = ZonePreloader(info.path, trim_zones(count, info.fps), self._cache)
        self._window_loader = WindowLoader(info.path, count, self._cache)
        self._preloader.start()
        self._window_loader.start()

        duration = (count - 1) / info.fps if info.fps > 0 else 0.0
        for spin in (self._ui.start_spin, self._ui.end_spin):
            spin.blockSignals(True)
            spin.setRange(0.0, duration)
            spin.blockSignals(False)
        self._ui.timeline.set_video(count, thumbnails)
        self._set_enabled(True)
        self._image = None
        self._ui.trim_viewer.setText(LOADING_TEXT)
        self._set_range(0, count - 1)
        self._go_to(0)

    @Slot(object, object)
    def set_thumbnails(self, info: VideoInfo, frames):
        if info == self._info:
            self._ui.timeline.set_thumbnails(frames)

    @Slot()
    def clear(self):
        self._stop_workers()
        self._info = None
        self._cache = None
        self._image = None
        self._wanted = None
        self._current = self._start = self._end = 0
        self._timer.stop()
        self._ui.timeline.clear()
        self._ui.trim_viewer.setText(NO_VIDEO_TEXT)
        self._ui.trim_time_label.setText(f"{_format_time(0)} / {_format_time(0)}")
        self._ui.duration_value_label.setText(_format_time(0))
        self._ui.frames_value_label.setText("0")
        self._ui.stitch_count_label.setText("0")
        self._ui.step_hint_label.setText("")
        self._set_enabled(False)

    def selection(self) -> TrimSelection | None:
        if self._info is None:
            return None
        return TrimSelection(self._info.path, self._start, self._end,
                             self._ui.step_spin.value())

    def pause(self):
        self._stop_playback()

    def shutdown(self):
        workers = [self._preloader, self._window_loader, self._reader]
        self._stop_workers()
        for worker in workers:
            if worker is not None:
                worker.join(timeout=1)

    def eventFilter(self, watched, event):
        if watched is self._ui.trim_viewer and event.type() == QEvent.Type.Resize:
            self._render()
        return super().eventFilter(watched, event)

    def _set_enabled(self, enabled: bool):
        ui = self._ui
        for widget in (ui.prev_frame_button, ui.trim_play_button, ui.next_frame_button,
                       ui.timeline, ui.start_spin, ui.set_start_button, ui.end_spin,
                       ui.set_end_button, ui.step_spin, ui.sampled_preview_check,
                       ui.continue_to_stitching_button):
            widget.setEnabled(enabled)

    def _playback_step(self) -> int:
        if self._ui.sampled_preview_check.isChecked():
            return self._ui.step_spin.value()
        return 1

    def _neighbour(self, direction: int) -> int:
        step = self._playback_step()
        offset = self._current - self._start
        if direction > 0:
            return self._start + (offset // step + 1) * step
        return self._start + (-(-offset // step) - 1) * step

    def _on_step_changed(self):
        self._update_summary()
        if self._ui.sampled_preview_check.isChecked():
            self._restart_playback()

    def _frame_at(self, seconds: float) -> int:
        return round(seconds * self._info.fps) if self._info else 0

    def _on_start_changed(self, index: int):
        self._set_range(index, self._end)
        self._go_to(self._start)

    def _on_end_changed(self, index: int):
        self._set_range(self._start, index)
        self._go_to(self._end)

    def _set_range(self, start: int, end: int):
        if self._info is None:
            return
        last = self._info.frame_count - 1
        self._end = max(0, min(end, last))
        self._start = max(0, min(start, self._end))
        self._ui.timeline.set_range(self._start, self._end)
        fps = self._info.fps
        for spin, index in ((self._ui.start_spin, self._start), (self._ui.end_spin, self._end)):
            spin.blockSignals(True)
            spin.setValue(index / fps if fps > 0 else 0.0)
            spin.blockSignals(False)
        self._update_summary()

    def _update_summary(self):
        if self._info is None:
            return
        fps = self._info.fps
        step = self._ui.step_spin.value()
        frames = self._end - self._start + 1
        self._ui.duration_value_label.setText(_format_time(frames / fps if fps > 0 else 0.0))
        self._ui.frames_value_label.setText(str(frames))
        self._ui.stitch_count_label.setText(str(math.ceil(frames / step)))
        self._ui.step_hint_label.setText(f"≈ {fps / step:.1f} frames / s")

    def _go_to(self, index: int):
        if self._info is None:
            return
        self._stop_playback()
        self._current = max(0, min(index, self._info.frame_count - 1))
        self._ui.timeline.set_position(self._current)
        self._update_time()
        self._window_loader.request(self._current)
        image = self._cache.get(self._current)
        if image is not None:
            self._wanted = None
            self._show(image)
        else:
            self._wanted = self._current
            self._wake()

    def _update_time(self):
        fps = self._info.fps
        total = (self._info.frame_count - 1) / fps if fps > 0 else 0.0
        current = self._current / fps if fps > 0 else 0.0
        self._ui.trim_time_label.setText(f"{_format_time(current)} / {_format_time(total)}")

    def _show(self, image):
        self._image = image
        self._render()

    def _render(self):
        if self._image is None:
            return
        viewer = self._ui.trim_viewer
        pixmap = ndarray_to_pixmap(self._image).scaled(
            viewer.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        viewer.setPixmap(pixmap)

    def _toggle_playback(self):
        if self._frames is not None:
            self._stop_playback()
        else:
            self._start_playback()

    def _start_playback(self):
        if self._info is None or self._frames is not None:
            return
        if self._current >= self._info.frame_count - 1:
            self._go_to(self._start)
        self._frames = queue.Queue(maxsize=QUEUE_SIZE)
        self._held = None
        self._wanted = None
        self._reader = PlaybackReader(self._info.path, self._neighbour(1),
                                      self._info.frame_count, self._cache, self._frames,
                                      self._playback_step())
        self._reader.start()
        self._play_origin = self._current
        self._clock.start()
        self._ui.trim_play_button.setIcon(self._pause_icon)
        self._wake()

    def _restart_playback(self):
        if self._frames is not None:
            self._stop_playback()
            self._start_playback()

    def _stop_playback(self):
        if self._reader is not None:
            self._reader.stop()
            self._reader = None
        self._frames = None
        self._held = None
        self._ui.trim_play_button.setIcon(self._play_icon)

    def _advance_playback(self):
        if self._held is None:
            try:
                self._held = self._frames.get_nowait()
            except queue.Empty:
                if not self._reader.is_alive():
                    self._stop_playback()
                return
        if self._held is END_OF_VIDEO:
            self._stop_playback()
            return
        due = self._play_origin + int(self._clock.elapsed() * self._info.fps / 1000)
        index, image = self._held
        if index > due:
            return
        self._held = None
        if due - index > MAX_PLAYBACK_LAG:
            self._play_origin = index
            self._clock.restart()
        self._current = index
        self._ui.timeline.set_position(index)
        self._update_time()
        self._show(image)

    def _wake(self):
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self):
        if self._frames is not None:
            self._advance_playback()
        elif self._wanted is not None:
            image = self._cache.get(self._wanted)
            if image is not None:
                self._wanted = None
                self._show(image)

        preloading = self._preloader is not None and self._preloader.is_alive()
        self._ticks += 1
        if self._ticks % LOADED_REFRESH_TICKS == 0 or not preloading:
            self._refresh_loaded()
        if self._frames is None and self._wanted is None and not preloading:
            self._timer.stop()

    def _refresh_loaded(self):
        if self._preloader is not None:
            self._ui.timeline.set_loaded(self._preloader.loaded_ranges())

    def _stop_workers(self):
        self._stop_playback()
        for worker in (self._preloader, self._window_loader):
            if worker is not None:
                worker.stop()
        self._preloader = None
        self._window_loader = None
