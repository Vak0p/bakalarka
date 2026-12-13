from __future__ import annotations

import threading
from collections import OrderedDict

import cv2
import numpy as np

JPEG_QUALITY = 85
WINDOW_CAPACITY = 256


class FrameCache:
    def __init__(self, window_capacity: int = WINDOW_CAPACITY):
        self._lock = threading.Lock()
        self._pinned: dict[int, bytes] = {}
        self._window: OrderedDict[int, bytes] = OrderedDict()
        self._capacity = window_capacity

    def put(self, index: int, image: np.ndarray, pinned: bool = False) -> None:
        bgr = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        ok, buffer = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            return
        data = buffer.tobytes()
        with self._lock:
            if pinned:
                self._pinned[index] = data
                self._window.pop(index, None)
            elif index not in self._pinned:
                self._window[index] = data
                self._window.move_to_end(index)
                while len(self._window) > self._capacity:
                    self._window.popitem(last=False)

    def get(self, index: int) -> np.ndarray | None:
        with self._lock:
            data = self._pinned.get(index)
            if data is None:
                data = self._window.get(index)
                if data is not None:
                    self._window.move_to_end(index)
        if data is None:
            return None
        bgr = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            return None
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    def has(self, index: int) -> bool:
        with self._lock:
            return index in self._pinned or index in self._window
