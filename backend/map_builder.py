from __future__ import annotations

import threading

import cv2
import numpy as np

from backend.matchers import DEFAULT_MATCHER, Matcher, create_matcher
from backend.stitching import PREVIEW_SIZE, MapCanvas, TrimSelection, align_frames

PAUSE_CHECK_S = 0.1

LOADING = "Loading model"
MATCHING = "Matching frames"
DONE = "Done"


def _shrink(image: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    scale = PREVIEW_SIZE / max(width, height)
    if scale >= 1:
        return image.copy()
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


class MapBuilder(threading.Thread):
    def __init__(self, selection: TrimSelection, matcher: Matcher | None = None,
                 matcher_name: str = DEFAULT_MATCHER):
        super().__init__(daemon=True)
        self.selection = selection
        self.matcher = matcher
        self.matcher_name = matcher_name
        self.total = len(selection.frame_indices())
        self.stage = LOADING
        self.done = 0
        self.placed = 0
        self.preview: np.ndarray | None = None
        self.image: np.ndarray | None = None
        self.partial_image: np.ndarray | None = None
        self.error: str | None = None
        self._stop_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()

    @property
    def stopped(self) -> bool:
        return self._stop_event.is_set()

    @property
    def paused(self) -> bool:
        return not self._resume_event.is_set()

    def pause(self) -> None:
        self._resume_event.clear()

    def resume(self) -> None:
        self._resume_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()

    def run(self) -> None:
        try:
            self._build()
        except Exception as error:
            self.error = str(error) or type(error).__name__

    def _build(self) -> None:
        if self.matcher is None:
            self.matcher = create_matcher(self.matcher_name)

        self.stage = MATCHING
        canvas = MapCanvas()
        preview = MapCanvas(PREVIEW_SIZE, scale=0.5)
        for number, (frame, placement) in enumerate(align_frames(self.selection, self.matcher), 1):
            while not self._resume_event.wait(PAUSE_CHECK_S):
                self.partial_image = canvas.image
            self.partial_image = None
            if self.stopped:
                return
            if placement is not None:
                canvas.add(frame, placement)
                preview.add(frame, placement)
                self.preview = preview.image.copy()
                self.placed += 1
            self.done = number

        self.image = canvas.image
        self.preview = _shrink(canvas.image)
        self.stage = DONE
