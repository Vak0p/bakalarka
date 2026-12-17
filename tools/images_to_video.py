from __future__ import annotations

import argparse
import sys
from pathlib import Path

import av
import cv2
import numpy as np

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")


def read_image(path: Path) -> np.ndarray | None:
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        return None
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def output_size(width: int, height: int, max_width: int) -> tuple[int, int]:
    scale = min(1.0, max_width / width)
    return round(width * scale / 2) * 2, round(height * scale / 2) * 2


def convert(folder: Path, output: Path, fps: int, max_width: int) -> None:
    if not folder.is_dir():
        sys.exit(f"Folder does not exist: {folder}")
    images = sorted(path for path in folder.iterdir()
                    if path.suffix.lower() in IMAGE_EXTENSIONS)
    if not images:
        sys.exit(f"No images found in {folder}")

    first = read_image(images[0])
    if first is None:
        sys.exit(f"Cannot read {images[0]}")
    width, height = output_size(first.shape[1], first.shape[0], max_width)

    container = av.open(str(output), "w")
    stream = container.add_stream("libx264", rate=fps)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"
    stream.options = {"crf": "18"}

    written = 0
    for number, path in enumerate(images, 1):
        image = read_image(path)
        if image is None:
            print(f"Skipping unreadable image {path.name}")
            continue
        if image.shape[1] != width or image.shape[0] != height:
            image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
        frame = av.VideoFrame.from_ndarray(image, format="rgb24")
        for packet in stream.encode(frame):
            container.mux(packet)
        written += 1
        if number % 100 == 0:
            print(f"{number} / {len(images)} images")

    for packet in stream.encode():
        container.mux(packet)
    container.close()
    print(f"Saved {written} frames ({width} x {height}, {fps} fps) to {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Join a folder of images into a video.")
    parser.add_argument("folder", type=Path, help="folder with the images")
    parser.add_argument("output", type=Path, help="output video file, for example map.mp4")
    parser.add_argument("--fps", type=int, default=30, help="frames per second (default 30)")
    parser.add_argument("--max-width", type=int, default=1920,
                        help="larger images are scaled down to this width (default 1920)")
    args = parser.parse_args()
    convert(args.folder, args.output, args.fps, args.max_width)


if __name__ == "__main__":
    main()
