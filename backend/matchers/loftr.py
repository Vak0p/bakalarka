from __future__ import annotations

import cv2
import kornia.feature
import numpy as np
import torch

from backend.matchers.base import Matcher, Matches

MAX_SIZE = 640
WEIGHTS = "outdoor"


class LoftrMatcher(Matcher):
    name = "LoFTR"

    def __init__(self, max_size: int = MAX_SIZE, weights: str = WEIGHTS):
        self.max_size = max_size
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model = kornia.feature.LoFTR(pretrained=weights).to(self.device).eval()

    def match(self, image_a: np.ndarray, image_b: np.ndarray) -> Matches:
        tensor_a, scale_a = self._prepare(image_a)
        tensor_b, scale_b = self._prepare(image_b)
        with torch.inference_mode():
            result = self.model({"image0": tensor_a, "image1": tensor_b})
        return Matches(
            points_a=result["keypoints0"].cpu().numpy() * scale_a,
            points_b=result["keypoints1"].cpu().numpy() * scale_b,
            confidence=result["confidence"].cpu().numpy(),
        )

    def _prepare(self, image: np.ndarray) -> tuple[torch.Tensor, np.ndarray]:
        height, width = image.shape[:2]
        ratio = min(1.0, self.max_size / max(width, height))
        new_width = max(8, round(width * ratio / 8) * 8)
        new_height = max(8, round(height * ratio / 8) * 8)

        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        gray = cv2.resize(gray, (new_width, new_height), interpolation=cv2.INTER_AREA)
        tensor = torch.from_numpy(gray).float().div(255)[None, None].to(self.device)

        scale = np.array([width / new_width, height / new_height], dtype=np.float32)
        return tensor, scale
