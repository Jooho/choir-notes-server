"""The quick look at a page before it is read (POST /layout): where the songs on it begin.

One pass of the text reader over a smaller copy of the photo, and the page's own column
told from the brightness of the paper; no notes are read. See page.headings for what
counts as a heading.
"""
from __future__ import annotations

import threading

from .page import headings, page_bounds

# Large enough for a hymn number and a title, small enough to be read in a second or two.
LONGEST_SIDE = 2000
_reader = None
_lock = threading.Lock()  # one look at a time: the reader is shared


def _text_reader():
    global _reader
    if _reader is None:
        from rapidocr import RapidOCR
        from .lyrics import _UPRIGHT
        # Two threads: a page being read beside it (the engine) keeps the rest of the machine.
        _reader = RapidOCR(params={**_UPRIGHT, "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                                   "EngineConfig.onnxruntime.inter_op_num_threads": 1})
    return _reader


def upright_picture(image_path: str, longest: int | None = None):
    """The photo the way it is seen (turned by its EXIF orientation), as a BGR array, and its
    full (width, height). With `longest`, the picture is made no larger than that on its longest
    side while it is decoded (a JPEG is decoded at a fraction of its size straight away), so a
    large photo never sits in memory at full size."""
    import numpy as np
    from PIL import Image, ImageOps

    with Image.open(image_path) as opened:
        width, height = opened.size
        orientation = opened.getexif().get(0x0112, 1)
        if orientation in (5, 6, 7, 8):
            width, height = height, width
        if longest and max(width, height) > longest:
            opened.draft("RGB", (longest, longest))  # a JPEG: decoded at 1/2, 1/4 or 1/8 of its size
        picture = ImageOps.exif_transpose(opened).convert("RGB")
    shown = np.asarray(picture)[:, :, ::-1]
    if longest and max(shown.shape[:2]) > longest:
        import cv2
        scale = longest / max(shown.shape[:2])
        size = (max(1, round(shown.shape[1] * scale)), max(1, round(shown.shape[0] * scale)))
        return cv2.resize(shown, size, interpolation=cv2.INTER_AREA), (width, height)
    return shown.copy(), (width, height)


def bounds_of(picture) -> tuple[float, float]:
    """The columns of the page itself in a BGR picture (see page.page_bounds)."""
    import cv2
    import numpy as np

    grey = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    height, width = grey.shape
    scale = min(1.0, 1000 / max(height, width))
    small = cv2.resize(grey, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else grey
    rows = small.shape[0]
    profile = np.percentile(small[int(rows * 0.15):int(rows * 0.85)], 75, axis=0)
    left, right = page_bounds([float(value) for value in profile])
    return left / scale, right / scale


def find_headings(image_path: str) -> dict:
    """{"headings": [...], "height": h, "width": w} for the photo (see docs/api.md, POST /layout).
    Places are in the pixels of the photo as sent (turned upright), whatever size it was read at."""
    from .lyrics import _boxes

    small, (width, height) = upright_picture(image_path, LONGEST_SIDE)
    scale = small.shape[1] / width if width else 1.0
    with _lock:
        items = _boxes(_text_reader()(small), scale)
    left, right = bounds_of(small)
    found = headings(items, width, height, (left / scale, right / scale))
    return {"headings": found, "height": int(height), "width": int(width)}
