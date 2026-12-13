from __future__ import annotations

import math
from collections.abc import Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame

from backend.video import PreviewFrame
from frontend.qt_utils import ndarray_to_pixmap

ACCENT = QColor("#C38B6B")
TRACK_COLOR = QColor("#2B2C30")
BAR_COLOR = QColor("#3A3B3F")
LOADED_COLOR = QColor(195, 139, 107, 150)
DIM_COLOR = QColor(0, 0, 0, 160)
GRIP_COLOR = QColor(0, 0, 0, 140)
PLAYHEAD_COLOR = QColor("#FFFFFF")

SIDE_MARGIN = 10
TOP_MARGIN = 8
BAR_GAP = 6
BAR_HEIGHT = 3
HANDLE_WIDTH = 8
GRAB_DISTANCE = 8


class TrimTimeline(QFrame):
    seek_requested = Signal(int)
    start_changed = Signal(int)
    end_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(60)
        self._count = 0
        self._position = 0
        self._start = 0
        self._end = 0
        self._loaded: list[tuple[int, int]] = []
        self._thumbnails: list[tuple[int, QPixmap]] = []
        self._strip: QPixmap | None = None
        self._drag: str | None = None

    def set_video(self, frame_count: int, thumbnails: Sequence[PreviewFrame] = ()):
        self._count = frame_count
        self._position = 0
        self._start = 0
        self._end = max(frame_count - 1, 0)
        self._loaded = []
        self.set_thumbnails(thumbnails)

    def clear(self):
        self.set_video(0)

    def set_thumbnails(self, frames: Sequence[PreviewFrame]):
        self._thumbnails = [(frame.index, ndarray_to_pixmap(frame.image)) for frame in frames]
        self._strip = None
        self.update()

    def set_position(self, index: int):
        self._position = index
        self.update()

    def set_range(self, start: int, end: int):
        self._start = start
        self._end = end
        self.update()

    def set_loaded(self, ranges: Sequence[tuple[int, int]]):
        self._loaded = list(ranges)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._strip = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self._track()

        clip = QPainterPath()
        clip.addRoundedRect(track, 4, 4)
        painter.setClipPath(clip)
        painter.drawPixmap(track.topLeft(), self._strip_pixmap(track))
        if self._count:
            start_x, end_x = self._x(self._start), self._x(self._end)
            painter.fillRect(QRectF(track.left(), track.top(), start_x - track.left(),
                                    track.height()), DIM_COLOR)
            painter.fillRect(QRectF(end_x, track.top(), track.right() - end_x,
                                    track.height()), DIM_COLOR)
        painter.setClipping(False)

        bar = QRectF(track.left(), track.bottom() + BAR_GAP, track.width(), BAR_HEIGHT)
        painter.fillRect(bar, BAR_COLOR)
        if not self._count:
            return
        for first, stop in self._loaded:
            painter.fillRect(QRectF(self._x(first), bar.top(),
                                    self._x(stop - 1) - self._x(first) + 1, BAR_HEIGHT),
                             LOADED_COLOR)

        painter.setPen(QPen(ACCENT, 2))
        painter.drawLine(QPointF(start_x, track.top() + 1), QPointF(end_x, track.top() + 1))
        painter.drawLine(QPointF(start_x, track.bottom() - 1), QPointF(end_x, track.bottom() - 1))
        for x in (start_x, end_x):
            self._draw_handle(painter, x, track)

        x = self._x(self._position)
        painter.setPen(QPen(PLAYHEAD_COLOR, 2))
        painter.drawLine(QPointF(x, track.top()), QPointF(x, track.bottom()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PLAYHEAD_COLOR)
        painter.drawPolygon(QPolygonF([
            QPointF(x - 5, track.top() - 6), QPointF(x + 5, track.top() - 6),
            QPointF(x, track.top()),
        ]))

    def mousePressEvent(self, event):
        if not self._count or event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        self._drag = self._handle_at(x) or "position"
        self._drag_to(x)

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self._drag:
            self._drag_to(x)
        elif self._count and self._handle_at(x):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def _track(self) -> QRectF:
        height = self.height() - TOP_MARGIN - BAR_GAP - BAR_HEIGHT - 2
        return QRectF(SIDE_MARGIN, TOP_MARGIN, self.width() - 2 * SIDE_MARGIN, height)

    def _x(self, index: int) -> float:
        track = self._track()
        return track.left() + track.width() * index / max(self._count - 1, 1)

    def _index_at(self, x: float) -> int:
        track = self._track()
        ratio = (x - track.left()) / max(track.width(), 1)
        return max(0, min(self._count - 1, round(ratio * (self._count - 1))))

    def _handle_at(self, x: float) -> str | None:
        to_start = abs(x - self._x(self._start))
        to_end = abs(x - self._x(self._end))
        if min(to_start, to_end) > GRAB_DISTANCE:
            return None
        if to_start == to_end:
            return "start" if x < self._x(self._start) else "end"
        return "start" if to_start < to_end else "end"

    def _drag_to(self, x: float):
        index = self._index_at(x)
        if self._drag == "start":
            index = min(index, self._end)
            if index != self._start:
                self._start = index
                self.update()
                self.start_changed.emit(index)
        elif self._drag == "end":
            index = max(index, self._start)
            if index != self._end:
                self._end = index
                self.update()
                self.end_changed.emit(index)
        elif index != self._position:
            self._position = index
            self.update()
            self.seek_requested.emit(index)

    def _draw_handle(self, painter: QPainter, x: float, track: QRectF):
        handle = QRectF(x - HANDLE_WIDTH / 2, track.top(), HANDLE_WIDTH, track.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ACCENT)
        painter.drawRoundedRect(handle, 3, 3)
        painter.setPen(QPen(GRIP_COLOR, 1))
        middle = handle.center().y()
        for offset in (-4, 0, 4):
            painter.drawLine(QPointF(x - 2, middle + offset), QPointF(x + 2, middle + offset))

    def _strip_pixmap(self, track: QRectF) -> QPixmap:
        size = track.size().toSize()
        if self._strip is not None and self._strip.size() == size:
            return self._strip
        strip = QPixmap(size)
        strip.fill(TRACK_COLOR)
        if self._thumbnails and size.height() > 0:
            first = self._thumbnails[0][1]
            tile_width = max(8.0, size.height() * first.width() / first.height())
            tiles = math.ceil(size.width() / tile_width)
            painter = QPainter(strip)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            for tile in range(tiles):
                center = (tile + 0.5) * tile_width / max(size.width(), 1)
                target = center * max(self._count - 1, 0)
                _, pixmap = min(self._thumbnails, key=lambda item: abs(item[0] - target))
                painter.drawPixmap(QRectF(tile * tile_width, 0, tile_width, size.height()),
                                   pixmap, QRectF(pixmap.rect()))
            painter.fillRect(strip.rect(), QColor(0, 0, 0, 60))
            painter.end()
        self._strip = strip
        return strip
