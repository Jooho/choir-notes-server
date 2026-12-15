"""Tidies a photo of a page before it is read: cuts away what lies beside the page (the table, the
neighbouring page beyond the gutter) and wipes out the print of the other side of the sheet that
shows through thin paper. Both together make the reading steady; either one alone does not.
Off unless CHOIR_TIDY=1 (see main.py).

Nothing here makes the page "look nice": a filter that whitens everything faint also takes staff
lines and small words with it, and the reading collapses. Only faint marks that do not touch dark
print are removed; real strokes keep their soft edges.
"""
from __future__ import annotations

import cv2
import numpy as np

SMALL = 800            # the page is looked for on a copy this long
LEAST_PAGE = 0.2       # a "page" smaller than this share of the photo is not believed
LEAST_KEPT = 0.35      # and a cut that keeps less than this share of the photo is not made
GUTTER = 0.86          # a column this much darker than the page is the gutter
MARGIN = 0.004         # kept around the page, as a share of the photo's long side
WEAK = 0.90            # anything darker than this (paper = 1) is ink of some kind
STRONG = 0.55          # ink is real when it holds pixels in the darker part between black and paper


def page_box(img: np.ndarray) -> tuple[int, int, int, int]:
    """x0, y0, x1, y1 of the page: the largest bright, nearly colourless area, cut at the gutter
    when a neighbouring page shows. The whole photo when no page is found."""
    h, w = img.shape[:2]
    whole = (0, 0, w, h)
    s = SMALL / max(h, w)
    small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(cv2.GaussianBlur(small, (0, 0), 2), cv2.COLOR_BGR2HSV)
    value, saturation = hsv[..., 2], hsv[..., 1]
    limit, _ = cv2.threshold(value, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    paper_saturation = float(np.median(saturation[value >= np.percentile(value, 80)]))
    paper = ((value > limit) & (saturation < paper_saturation + 30)).astype(np.uint8)
    paper = cv2.morphologyEx(paper, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    paper = cv2.morphologyEx(paper, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(paper)
    if count < 2:
        return whole
    largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh = (int(v) for v in stats[largest, :4])
    if bw * bh < LEAST_PAGE * small.shape[0] * small.shape[1]:
        return whole
    blob = labels == largest
    cols = blob[y:y + bh].sum(0)
    rows = blob[:, x:x + bw].sum(1)
    xs = np.where(cols > 0.4 * cols.max())[0]
    ys = np.where(rows > 0.4 * rows.max())[0]
    x0, x1, y0, y1 = int(xs[0]), int(xs[-1]) + 1, int(ys[0]), int(ys[-1]) + 1
    # The gutter: a dark valley in the brightness of the columns, in the outer part of the page.
    grey = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    band = grey[y0 + (y1 - y0) // 6: y1 - (y1 - y0) // 6, x0:x1]
    if band.size == 0 or band.shape[1] < 20:
        return whole
    profile = cv2.blur(np.percentile(band, 75, axis=0).astype(np.float32).reshape(1, -1), (5, 1)).ravel()
    level = float(np.median(profile[int(len(profile) * 0.35):int(len(profile) * 0.65)]))
    n = len(profile)
    dark = profile < GUTTER * level
    cut0, cut1 = 0, n
    for side in (-1, 1):
        columns = range(int(n * 0.4), 0, -1) if side < 0 else range(int(n * 0.6), n - 1)
        first = next((i for i in columns if dark[i]), None)  # the valley nearest the middle
        if first is None:
            continue
        valley = []
        j = first
        while 0 <= j < n and dark[j]:
            valley.append(j)
            j += side
        # Paper again beyond the valley: cut at its darkest column. Else it is the edge: cut where it starts.
        cut = valley[int(np.argmin(profile[valley]))] if 0 <= j < n else valley[0]
        # The fold of an open book leans in a photo: its darkest column over the whole height lies
        # inside the page at one end of it, and cutting there took the beginning of the upper lines
        # of music with it (clefs and the line that joins two staves gone, every staff read as a
        # line of its own). The cut goes where the fold is furthest out.
        if 0 <= j < n:
            cut = _outermost(grey[y0:y1, x0:x1], cut, side, GUTTER * level)
        if side < 0:
            cut0 = cut
        else:
            cut1 = cut
    margin = int(MARGIN * max(h, w))
    box = (max(0, int((x0 + cut0) / s) - margin), max(0, int(y0 / s) - margin),
           min(w, int((x0 + cut1) / s) + margin), min(h, int(y1 / s) + margin))
    if (box[2] - box[0]) * (box[3] - box[1]) < LEAST_KEPT * w * h:
        return whole
    return box


def _outermost(page: np.ndarray, cut: int, side: int, dark: float, bands: int = 8) -> int:
    """The fold followed down the page in `bands` strips: in each, its darkest column near `cut`;
    the one furthest from the middle of the page (side -1: the leftmost, 1: the rightmost)."""
    height, width = page.shape[:2]
    reach = max(3, int(0.08 * width))
    low, high = max(0, cut - reach), min(width, cut + reach + 1)
    found = [cut]
    for band in range(bands):
        strip = page[band * height // bands:(band + 1) * height // bands, low:high]
        if strip.shape[0] < 4 or strip.shape[1] < 3:
            continue
        profile = cv2.blur(np.percentile(strip, 75, axis=0).astype(np.float32).reshape(1, -1), (3, 1)).ravel()
        at = int(np.argmin(profile))
        if profile[at] < dark:
            found.append(low + at)
    return min(found) if side < 0 else max(found)


def _paper(grey: np.ndarray) -> np.ndarray:
    """The brightness of the paper around every pixel (print closed away, then smoothed)."""
    k = max(15, (max(grey.shape) // 60) | 1)
    closed = cv2.morphologyEx(grey, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    return cv2.GaussianBlur(cv2.medianBlur(closed, min(k, 255)), (0, 0), k / 2)


def without_show_through(img: np.ndarray) -> np.ndarray:
    """The page in grey with the faint print of its other side wiped out: every connected mark
    stays only when it holds really dark pixels (dark measured against this page's own black)."""
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    n = np.clip(grey.astype(np.float32) / np.maximum(_paper(grey).astype(np.float32), 1), 0, 1)
    core = (n <= cv2.erode(n, np.ones((3, 3), np.uint8)) + 1e-6) & (n < 0.93)  # the middle of each stroke
    black = float(np.percentile(n[core], 10)) if core.any() else 0.2
    strong = black + STRONG * (1 - black)
    ink = (n < WEAK).astype(np.uint8)
    count, labels = cv2.connectedComponents(ink, connectivity=8)
    real = np.zeros(count, bool)
    real[np.unique(labels[n < strong])] = True
    real[0] = False
    out = n.copy()
    out[(ink > 0) & ~real[labels]] = 1.0
    light = ink == 0
    out[light] = 1.0 - (1.0 - out[light]) * 0.5  # the haze that is no mark at all: halved
    return np.clip(out * 255, 0, 255).astype(np.uint8)


def tidy(source: str, target: str, framed: bool = False) -> bool:
    """Writes the tidied picture of `source` to `target` (a PNG); False, and nothing written, when
    the picture cannot be opened. `framed`: the person marked the music on the photo themselves;
    then no page is looked for and nothing is cut away, only what shows through is wiped out."""
    img = cv2.imread(source, cv2.IMREAD_COLOR)
    if img is None:
        return False
    x0, y0, x1, y1 = (0, 0, img.shape[1], img.shape[0]) if framed else page_box(img)
    return bool(cv2.imwrite(target, without_show_through(img[y0:y1, x0:x1])))
