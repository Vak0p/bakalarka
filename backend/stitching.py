from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import cv2
import numpy as np

from backend.matchers import Matcher
from backend.matchers.base import Matches
from backend.video import VideoSource

FRAME_WIDTH = 1280
MIN_INLIERS = 30
RANSAC_THRESHOLD = 3.0
MAX_MAP_SIZE = 10000
PREVIEW_SIZE = 1280
CANVAS_RESERVE = 512


@dataclass
class TrimSelection:
    path: Path
    start: int
    end: int
    step: int

    def frame_indices(self) -> range:
        return range(self.start, self.end + 1, self.step)


@dataclass
class Placement:
    index: int
    matrix: np.ndarray
    corners: np.ndarray


def read_frames(selection: TrimSelection,
                width: int = FRAME_WIDTH) -> Iterator[tuple[int, np.ndarray]]:
    with VideoSource(selection.path) as source:
        for index in selection.frame_indices():
            source.advance_to(index)
            yield index, source.read_next(width)


def frame_corners(frame: np.ndarray) -> np.ndarray:
    height, width = frame.shape[:2]
    return np.float32([[0, 0], [width, 0], [width, height], [0, height]])


def transform_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    return cv2.perspectiveTransform(points.reshape(-1, 1, 2), matrix).reshape(-1, 2)


def estimate_motion(matches: Matches) -> np.ndarray | None:
    if len(matches) < MIN_INLIERS:
        return None
    matrix, inliers = cv2.estimateAffinePartial2D(
        matches.points_b, matches.points_a,
        method=cv2.RANSAC, ransacReprojThreshold=RANSAC_THRESHOLD)
    if matrix is None or inliers.sum() < MIN_INLIERS:
        return None
    return np.vstack([matrix, [0, 0, 1]])


def align_frames(selection: TrimSelection,
                 matcher: Matcher) -> Iterator[tuple[np.ndarray, Placement | None]]:
    previous = None
    previous_matrix = np.eye(3)
    for index, frame in read_frames(selection):
        if previous is None:
            matrix = np.eye(3)
        else:
            motion = estimate_motion(matcher.match(previous, frame))
            if motion is None:
                yield frame, None
                continue
            matrix = previous_matrix @ motion
        previous = frame
        previous_matrix = matrix
        yield frame, Placement(index, matrix, transform_points(frame_corners(frame), matrix))


def paste_frame(image: np.ndarray, frame: np.ndarray, matrix: np.ndarray) -> None:
    scale = np.sqrt(abs(np.linalg.det(matrix[:2, :2])))
    if scale < 0.5:
        height, width = frame.shape[:2]
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        frame = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
        matrix = matrix @ np.diag([width / size[0], height / size[1], 1])

    points = transform_points(frame_corners(frame), matrix)
    x0, y0 = np.maximum(np.floor(points.min(axis=0)).astype(int), 0)
    x1, y1 = np.minimum(np.ceil(points.max(axis=0)).astype(int),
                        [image.shape[1], image.shape[0]])
    if x1 <= x0 or y1 <= y0:
        return

    shift = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]]) @ matrix
    size = (int(x1 - x0), int(y1 - y0))
    patch = cv2.warpPerspective(frame, shift, size)
    mask = np.full(frame.shape[:2], 255, dtype=np.uint8)
    mask = cv2.warpPerspective(mask, shift, size)
    mask = cv2.compare(mask, 255, cv2.CMP_EQ)
    cv2.copyTo(patch, mask, image[y0:y1, x0:x1])


class MapCanvas:
    def __init__(self, max_size: int = MAX_MAP_SIZE, scale: float = 1.0,
                 reserve: int = CANVAS_RESERVE):
        self.max_size = max_size
        self.scale = scale
        self.reserve = reserve
        self.canvas: np.ndarray | None = None
        self.left = 0
        self.top = 0
        self.bounds = (0, 0, 0, 0)

    @property
    def image(self) -> np.ndarray | None:
        if self.canvas is None:
            return None
        left, top, right, bottom = self.bounds
        return self.canvas[top - self.top:bottom - self.top, left - self.left:right - self.left]

    def add(self, frame: np.ndarray, placement: Placement) -> None:
        points = placement.corners * self.scale
        left, top = np.floor(points.min(axis=0)).astype(int)
        right, bottom = np.ceil(points.max(axis=0)).astype(int)
        if self.canvas is not None:
            old_left, old_top, old_right, old_bottom = self.bounds
            left, top = min(left, old_left), min(top, old_top)
            right, bottom = max(right, old_right), max(bottom, old_bottom)
        if max(right - left, bottom - top) > self.max_size:
            self._halve()
            self.add(frame, placement)
            return

        self.bounds = (left, top, right, bottom)
        if not self._fits():
            self._grow()
        offset = np.array([[self.scale, 0, -self.left], [0, self.scale, -self.top], [0, 0, 1]])
        paste_frame(self.canvas, frame, offset @ placement.matrix)

    def _fits(self) -> bool:
        if self.canvas is None:
            return False
        height, width = self.canvas.shape[:2]
        left, top, right, bottom = self.bounds
        return (left >= self.left and top >= self.top
                and right <= self.left + width and bottom <= self.top + height)

    def _grow(self) -> None:
        left, top, right, bottom = self.bounds
        left, top = left - self.reserve, top - self.reserve
        right, bottom = right + self.reserve, bottom + self.reserve
        if self.canvas is not None:
            height, width = self.canvas.shape[:2]
            left, top = min(left, self.left), min(top, self.top)
            right, bottom = max(right, self.left + width), max(bottom, self.top + height)

        canvas = np.zeros((bottom - top, right - left, 3), dtype=np.uint8)
        if self.canvas is not None:
            height, width = self.canvas.shape[:2]
            x, y = self.left - left, self.top - top
            canvas[y:y + height, x:x + width] = self.canvas
        self.canvas, self.left, self.top = canvas, left, top

    def _halve(self) -> None:
        self.scale /= 2
        if self.canvas is None:
            return
        height, width = self.canvas.shape[:2]
        size = (max(1, width // 2), max(1, height // 2))
        self.canvas = cv2.resize(self.canvas, size, interpolation=cv2.INTER_AREA)
        self.left //= 2
        self.top //= 2

        left, top, right, bottom = self.bounds
        height, width = self.canvas.shape[:2]
        self.bounds = (max(left // 2, self.left), max(top // 2, self.top),
                       min(-(-right // 2), self.left + width),
                       min(-(-bottom // 2), self.top + height))


def save_map(path: Path, image: np.ndarray) -> None:
    bgr = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    ok, buffer = cv2.imencode(path.suffix, bgr)
    if not ok:
        raise ValueError(f"Could not encode the map as {path.suffix}")
    path.write_bytes(buffer.tobytes())
