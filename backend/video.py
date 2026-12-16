from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import av
import numpy as np

SUPPORTED_EXTENSIONS = (".mp4", ".mov", ".avi", ".mkv", ".webm")
MAX_SKIP_FRAMES = 64


class VideoError(Exception):
    pass


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    frame_count: int
    size_bytes: int

    @property
    def duration_s(self) -> float:
        return self.frame_count / self.fps if self.fps > 0 else 0.0


@dataclass(frozen=True)
class PreviewFrame:
    index: int
    time_s: float
    image: np.ndarray


class VideoSource:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise VideoError(f"File does not exist: {self.path}")
        if self.path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise VideoError(f"Unsupported format: {self.path.suffix}")

        try:
            self._container = av.open(str(self.path))
        except av.FFmpegError as error:
            raise VideoError(f"Could not open video: {self.path.name}") from error
        if not self._container.streams.video:
            self._container.close()
            raise VideoError(f"No video stream in {self.path.name}")

        self._stream = self._container.streams.video[0]
        self._stream.thread_type = "AUTO"
        self._start = self._stream.start_time or 0
        self._frames = self._container.decode(self._stream)
        self._pending = None
        self._next = 0
        try:
            first = self._decode()
        except VideoError:
            self._container.close()
            raise
        self._pending = first
        self._turns = round(first.rotation / 90) % 4

        fps = float(self._stream.average_rate or self._stream.guessed_rate or 0)
        width, height = first.width, first.height
        if self._turns % 2:
            width, height = height, width
        self.info = VideoInfo(
            path=self.path,
            width=width,
            height=height,
            fps=fps,
            frame_count=self._frame_count(fps),
            size_bytes=self.path.stat().st_size,
        )
        if fps <= 0 or self.info.frame_count <= 0:
            self._container.close()
            raise VideoError("Could not determine the number of frames")

    def seek(self, index: int) -> None:
        index = max(0, min(index, self.info.frame_count - 1))
        if index == self._next:
            return
        target = self._start + round(index / self.info.fps / self._stream.time_base)
        try:
            self._container.seek(target, stream=self._stream, backward=True, any_frame=False)
        except av.FFmpegError as error:
            self._next = -1
            raise VideoError(f"Could not seek to frame {index}") from error
        self._frames = self._container.decode(self._stream)
        self._pending = None
        self._next = index
        while True:
            frame = self._decode()
            if frame.pts is not None and self._index_of(frame) >= index:
                self._pending = frame
                return

    def read_next(self, max_width: int | None = None) -> np.ndarray:
        frame = self._decode()
        self._next += 1
        return self._to_rgb(frame, max_width)

    def skip(self) -> None:
        self._decode()
        self._next += 1

    def advance_to(self, index: int) -> None:
        if 0 <= index - self._next <= MAX_SKIP_FRAMES:
            while self._next < index:
                self.skip()
        else:
            self.seek(index)

    def read_frame(self, index: int, max_width: int | None = None) -> np.ndarray:
        self.seek(index)
        return self.read_next(max_width)

    def close(self) -> None:
        self._container.close()

    def __enter__(self) -> VideoSource:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _decode(self) -> av.VideoFrame:
        if self._pending is not None:
            frame, self._pending = self._pending, None
            return frame
        try:
            return next(self._frames)
        except (StopIteration, av.FFmpegError) as error:
            index, self._next = self._next, -1
            raise VideoError(f"Could not read frame {index}") from error

    def _index_of(self, frame: av.VideoFrame) -> int:
        return round(float((frame.pts - self._start) * self._stream.time_base) * self.info.fps)

    def _frame_count(self, fps: float) -> int:
        if self._stream.frames > 0:
            return self._stream.frames
        if self._stream.duration:
            return int(float(self._stream.duration * self._stream.time_base) * fps)
        if self._container.duration:
            return int(self._container.duration / av.time_base * fps)
        return 0

    def _to_rgb(self, frame: av.VideoFrame, max_width: int | None) -> np.ndarray:
        display_width = frame.height if self._turns % 2 else frame.width
        if max_width is not None and display_width > max_width:
            scale = max_width / display_width
            image = frame.to_ndarray(width=round(frame.width * scale),
                                     height=round(frame.height * scale),
                                     format="rgb24", interpolation="AREA")
        else:
            image = frame.to_ndarray(format="rgb24")
        if self._turns:
            image = np.ascontiguousarray(np.rot90(image, self._turns))
        return image


def iter_preview_frames(path: str | Path, count: int = 100,
                        max_width: int = 480) -> Iterator[PreviewFrame]:
    with VideoSource(path) as source:
        info = source.info
        count = min(count, info.frame_count)
        for i in range(count):
            index = int((i + 0.5) * info.frame_count / count)
            source.advance_to(index)
            image = source.read_next(max_width)
            time_s = index / info.fps if info.fps > 0 else 0.0
            yield PreviewFrame(index, time_s, image)
