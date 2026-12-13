from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Matches:
    points_a: np.ndarray
    points_b: np.ndarray
    confidence: np.ndarray

    def __len__(self) -> int:
        return len(self.confidence)


class Matcher:
    name = ""

    def match(self, image_a: np.ndarray, image_b: np.ndarray) -> Matches:
        raise NotImplementedError
