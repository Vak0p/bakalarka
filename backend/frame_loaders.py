from __future__ import annotations

import queue
import threading
from pathlib import Path

from backend.frame_cache import FrameCache
from backend.video import VideoError, VideoSource

ZONE_SECONDS = 120
WINDOW_RADIUS = 16
QUEUE_SIZE = 16
FRAME_WIDTH = 640

END_OF_VIDEO = object()


def trim_zones(frame_count: int, fps: float,
               seconds: float = ZONE_SECONDS) -> list[tuple[int, int]]:
    size = min(frame_count, max(1, round(seconds * fps)))
    zones = [(0, size)]
    if frame_count > size:
        zones.append((max(size, frame_count - size), frame_count))
    return zones


class _VideoWorker(threading.Thread):
    def __init__(self, path: Path):
        super().__init__(daemon=True)
        self._path = path
        self._stop_event = threading.Event()
        self.error: str | None = None

    @property
    def stopped(self) -> bool:
        return self._stop_event.is_set()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        try:
            with VideoSource(self._path) as source:
                self._work(source)
        except VideoError as error:
            self.error = str(error)

    def _work(self, source: VideoSource) -> None:
        raise NotImplementedError


class ZonePreloader(_VideoWorker):
    def __init__(self, path: Path, zones: list[tuple[int, int]], cache: FrameCache,
                 width: int = FRAME_WIDTH):
        super().__init__(path)
        self._zones = zones
        self._cache = cache
        self._width = width
        self._progress = [start for start, _ in zones]

    def loaded_ranges(self) -> list[tuple[int, int]]:
        return [(start, done) for (start, _), done in zip(self._zones, self._progress)
                if done > start]

    def _work(self, source: VideoSource) -> None:
        for zone, (start, stop) in enumerate(self._zones):
            source.seek(start)
            for index in range(start, stop):
                if self.stopped:
                    return
                try:
                    image = source.read_next(self._width)
                except VideoError:
                    break
                self._cache.put(index, image, pinned=True)
                self._progress[zone] = index + 1


class WindowLoader(_VideoWorker):
    def __init__(self, path: Path, frame_count: int, cache: FrameCache,
                 radius: int = WINDOW_RADIUS, width: int = FRAME_WIDTH):
        super().__init__(path)
        self._frame_count = frame_count
        self._cache = cache
        self._radius = radius
        self._width = width
        self._condition = threading.Condition()
        self._request: int | None = None

    def request(self, index: int) -> None:
        with self._condition:
            self._request = index
            self._condition.notify()

    def stop(self) -> None:
        super().stop()
        with self._condition:
            self._condition.notify()

    def _work(self, source: VideoSource) -> None:
        while True:
            with self._condition:
                while self._request is None and not self.stopped:
                    self._condition.wait()
                if self.stopped:
                    return
                index, self._request = self._request, None
            try:
                self._load_window(source, index)
            except VideoError:
                continue

    def _has_request(self) -> bool:
        with self._condition:
            return self._request is not None

    def _load_window(self, source: VideoSource, index: int) -> None:
        first = max(0, index - self._radius)
        last = min(self._frame_count - 1, index + self._radius)
        missing = next((i for i in range(first, last + 1) if not self._cache.has(i)), None)
        if missing is None:
            return
        source.seek(missing)
        for i in range(missing, last + 1):
            if self.stopped or (i > index and self._has_request()):
                return
            if self._cache.has(i):
                source.skip()
            else:
                self._cache.put(i, source.read_next(self._width))


class PlaybackReader(_VideoWorker):
    def __init__(self, path: Path, first: int, frame_count: int, cache: FrameCache,
                 frames: queue.Queue, step: int = 1, width: int = FRAME_WIDTH):
        super().__init__(path)
        self._first = first
        self._frame_count = frame_count
        self._cache = cache
        self._frames = frames
        self._step = step
        self._width = width

    def _work(self, source: VideoSource) -> None:
        for index in range(self._first, self._frame_count, self._step):
            image = self._cache.get(index)
            if image is None:
                try:
                    source.advance_to(index)
                    image = source.read_next(self._width)
                except VideoError:
                    break
            if not self._put((index, image)):
                return
        self._put(END_OF_VIDEO)

    def _put(self, item) -> bool:
        while not self.stopped:
            try:
                self._frames.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False
