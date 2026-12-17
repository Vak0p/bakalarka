from functools import partial

from PySide6.QtCore import QEvent, QObject, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QMessageBox

from backend.video import (SUPPORTED_EXTENSIONS, PreviewFrame, VideoError, VideoInfo,
                           VideoSource)
from frontend.widgets.frame_player import FramePlayer
from frontend.workers import PreviewWorker

PREVIEW_FRAMES = 100
PREVIEW_MAX_WIDTH = 480
LOADING_TOOLTIP = "Available once the video preview has finished loading"
EMPTY_PAGE, LOADED_PAGE = range(2)


def _format_duration(seconds: float) -> str:
    total = round(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 ** 3:
        return f"{size_bytes / 1024 ** 3:.2f} GB"
    return f"{size_bytes / 1024 ** 2:.1f} MB"


class UploadPageController(QObject):
    video_loaded = Signal(object)
    preview_ready = Signal(object, object)
    video_removed = Signal()
    continue_requested = Signal()

    def __init__(self, window, ui):
        super().__init__(window)
        self._window = window
        self._ui = ui
        self._worker: PreviewWorker | None = None
        self._job_id = 0
        self._frames: list[PreviewFrame] = []
        self.info: VideoInfo | None = None

        self._player = FramePlayer(ui.preview_view, ui.preview_slider,
                                   ui.preview_play_button, ui.preview_time_label)

        formats = ", ".join(ext.lstrip(".").upper() for ext in SUPPORTED_EXTENSIONS)
        ui.formats_label.setText(f"Supported video formats: {formats}")
        ui.upload_stack.setCurrentIndex(EMPTY_PAGE)

        ui.drag_and_drop_zone.setAcceptDrops(True)
        ui.drag_and_drop_zone.installEventFilter(self)
        ui.upload_button.clicked.connect(self._choose_file)
        ui.continue_to_trimming_button.clicked.connect(self.continue_requested)
        ui.replace_video_button.clicked.connect(self._choose_file)
        ui.remove_video_button.clicked.connect(self._remove_video)

    def eventFilter(self, watched, event):
        if watched is self._ui.drag_and_drop_zone:
            event_type = event.type()
            if event_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
                if event.mimeData().hasUrls():
                    event.acceptProposedAction()
                    return True
            elif event_type == QEvent.Type.Drop:
                urls = event.mimeData().urls()
                if urls:
                    event.acceptProposedAction()
                    QTimer.singleShot(0, partial(self.load_video, urls[0].toLocalFile()))
                    return True
        return super().eventFilter(watched, event)

    def load_video(self, path: str):
        try:
            with VideoSource(path) as source:
                info = source.info
        except VideoError as error:
            QMessageBox.warning(self._window, "Cannot load video", str(error))
            return

        self._begin(info)
        self._player.begin(PREVIEW_FRAMES)

        worker = PreviewWorker(self._job_id, str(info.path), PREVIEW_FRAMES, PREVIEW_MAX_WIDTH)
        worker.signals.frame_ready.connect(self._on_frame)
        worker.signals.finished.connect(self._on_finished)
        worker.signals.failed.connect(self._on_failed)
        self._worker = worker
        QThreadPool.globalInstance().start(worker)

        self.video_loaded.emit(info)

    @Slot(object, object)
    def load_cached(self, info: VideoInfo, frames):
        path = info.path
        if not frames or not path.is_file() or path.stat().st_size != info.size_bytes:
            self.load_video(str(path))
            return

        self._begin(info)
        self._frames = list(frames)
        self._player.set_frames(frames)
        self._enable_continue()
        self.video_loaded.emit(info)

    @property
    def frames(self) -> list[PreviewFrame]:
        return list(self._frames)

    def shutdown(self):
        self._cancel_preview()

    def _begin(self, info: VideoInfo):
        self._cancel_preview()
        self.info = info
        self._frames = []
        self._show_video_info(info)

    def _show_video_info(self, info: VideoInfo):
        ui = self._ui
        ui.video_name_label.set_full_text(info.path.name)
        ui.video_path_label.set_full_text(str(info.path.absolute()))
        ui.video_resolution_label.setText(f"{info.width} × {info.height}")
        ui.video_frame_rate_label.setText(f"{round(info.fps, 2):g} fps")
        ui.video_duration_label.setText(_format_duration(info.duration_s))
        ui.video_size_label.setText(_format_size(info.size_bytes))

        ui.continue_to_trimming_button.setEnabled(False)
        ui.continue_to_trimming_button.setToolTip(LOADING_TOOLTIP)
        ui.upload_stack.setCurrentIndex(LOADED_PAGE)

    def _enable_continue(self):
        self._ui.continue_to_trimming_button.setEnabled(True)
        self._ui.continue_to_trimming_button.setToolTip("")

    def _remove_video(self):
        self._cancel_preview()
        self.info = None
        self._frames = []
        self._player.clear()
        self._ui.upload_stack.setCurrentIndex(EMPTY_PAGE)
        self.video_removed.emit()

    def _choose_file(self):
        extensions = " ".join(f"*{ext}" for ext in SUPPORTED_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(
            self._window, "Choose video file", "", f"Video files ({extensions})"
        )
        if path:
            self.load_video(path)

    def _cancel_preview(self):
        self._job_id += 1
        if self._worker:
            self._worker.cancel()
            self._worker = None

    @Slot(int, object)
    def _on_frame(self, job_id, frame):
        if job_id == self._job_id:
            self._frames.append(frame)
            self._player.add_frame(frame)

    @Slot(int)
    def _on_finished(self, job_id):
        if job_id == self._job_id:
            self._player.finish()
            self._enable_continue()
            self.preview_ready.emit(self.info, list(self._frames))

    @Slot(int, str)
    def _on_failed(self, job_id, message):
        if job_id == self._job_id:
            self._player.finish()
            QMessageBox.warning(self._window, "Preview failed", message)
