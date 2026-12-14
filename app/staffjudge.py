"""Which of the staves the engine found are printed on this page, decided in one place.

The engine finds staves that are not there: the back of the page showing through the paper, a
dark shadow over the page, a scrap of a staff at the edge, a slice of the neighbouring page.
reader.py describes every staff it found on a "card" of plain numbers (see `CARD_FIELDS`) and
asks `judge` which to keep. Nothing here knows the engine or the picture, so the decision can be
tested alone and replayed on saved cards: every limit is in `LIMITS`.

A card (all lengths in pixels of the picture the engine read):
  x0, x1      where the staff's lines begin and end
  top, bottom its top and bottom line (the middle of the staff is between them)
  unit        the distance between two lines
  ink         how dark its lines are: the darkest pixel on each line over the paper's brightness
              around this staff (1 = paper, near 0 = black). Around it, not over the whole photo:
              a page lit unevenly has a faint real staff in its shadow and bright show-through
              in its light.
  bars        barlines found on it (ink from the top line to the bottom one, and no further)
  notes       noteheads the engine found on it
The page: width and height of the picture.

From these `features` works out numbers that compare a staff with the others of its page (a
dim photo has every staff light; a page photographed small has every staff short).
"""
from __future__ import annotations

from statistics import median

try:  # as part of the server (app.staffjudge), or beside reader.py (which runs as a program of its own)
    from .page import at_edge, column_at, main_column
except ImportError:
    from page import at_edge, column_at, main_column

CARD_FIELDS = ("x0", "x1", "top", "bottom", "unit", "ink", "bars", "notes")

# Every limit of the decision.
LIMITS = {
    # The back of the page showing through: lines this light against the paper around them ...
    "faint_ink": 0.85,
    # ... with this share of the contrast of the page's usual staff, or less.
    "faint_share": 0.3,
    # Somewhat faint, and nothing of music on it: lines this light ...
    "soft_ink": 0.85,
    # ... with this share of the usual contrast, or less ...
    "soft_share": 0.5,
    # ... no barline, and no more noteheads than this. Real staves have barlines and notes.
    "soft_notes": 12,
    # A shadow or a scrap: this much shorter than the page's usual staff, or more ...
    "stub_width": 0.35,
    # ... with no more barlines than this ...
    "stub_bars": 0,
    # ... and no more noteheads than this (a short last line of music has its notes).
    "stub_notes": 2,
    # A slice of the neighbouring page: less than this share of it inside the page's column of staves.
    "off_inside": 0.5,
    # A piece cut off by the edge of the photo: at the edge and this short against the column.
    "edge_width": 0.35,
}


def features(cards: list[dict], page: dict) -> list[dict]:
    """For every card, the numbers the decision is made on (relative to the page's other staves)."""
    if not cards:
        return []
    # The usual staff is one with barlines: on a page with many staves from the back showing through
    # (a page that ends early, its lower half empty) the faint ones would pull a plain median down.
    known = [card for card in cards if card.get("ink") is not None]
    measured = [card for card in known if card.get("bars", 0) > 0] or known
    usual_contrast = median(1 - card["ink"] for card in measured) if measured else None
    usual_width = median(card["x1"] - card["x0"] for card in cards) or 1.0
    usual_unit = median(card["unit"] for card in cards) or 1.0
    height = float(page.get("height") or 1.0)
    result = []
    for index, card in enumerate(cards):
        size = max(card["bottom"] - card["top"], 1.0)
        above = cards[index - 1] if index > 0 else None
        below = cards[index + 1] if index + 1 < len(cards) else None
        ink = card.get("ink")
        result.append({
            "ink": ink,
            "contrast": (1 - ink) / usual_contrast if ink is not None and usual_contrast else None,
            "width": (card["x1"] - card["x0"]) / usual_width,
            "unit": card["unit"] / usual_unit,
            "bars": card.get("bars", 0),
            "notes": card.get("notes", 0),
            "y": (card["top"] + card["bottom"]) / 2 / height,
            "gap_above": (card["top"] - above["bottom"]) / size if above else None,
            "gap_below": (below["top"] - card["bottom"]) / size if below else None,
        })
    return result


def _box(card: dict) -> dict:
    return {"x0": card["x0"], "x1": card["x1"], "y": (card["top"] + card["bottom"]) / 2}


def judge(cards: list[dict], page: dict, limits: dict | None = None) -> list[tuple[bool, str]]:
    """For every card (top to bottom): (keep, why). `why` is "" for a staff that is kept.

    First the staves that are not printed at all (faint, a stub); then, from the staves left, the
    page's column of staves, and what lies outside it (the neighbouring page, a piece cut off)."""
    limits = {**LIMITS, **(limits or {})}
    if len(cards) < 2:
        return [(True, "")] * len(cards)
    seen = features(cards, page)
    verdict: list[tuple[bool, str]] = []
    for feature in seen:
        if (feature["ink"] is not None and feature["contrast"] is not None and feature["ink"] > limits["faint_ink"]
                and feature["contrast"] < limits["faint_share"]):
            verdict.append((False, "faint"))
        elif (feature["ink"] is not None and feature["contrast"] is not None and feature["ink"] > limits["soft_ink"]
              and feature["contrast"] < limits["soft_share"] and feature["bars"] == 0
              and feature["notes"] <= limits["soft_notes"]):
            verdict.append((False, "faint, no barlines"))
        elif (feature["width"] < limits["stub_width"] and feature["bars"] <= limits["stub_bars"]
              and feature["notes"] <= limits["stub_notes"]):
            verdict.append((False, "stub"))
        else:
            verdict.append((True, ""))
    boxes = [_box(card) for card, (keep, _) in zip(cards, verdict) if keep]
    column = main_column(boxes)
    if column is None:
        return verdict
    width = float(page.get("width") or 1.0)
    for index, card in enumerate(cards):
        if not verdict[index][0]:
            continue
        box = _box(card)
        left, right = column_at(column, box["y"])
        own = max(box["x1"] - box["x0"], 1.0)
        inside = max(0.0, min(box["x1"], right) - max(box["x0"], left))
        if inside < limits["off_inside"] * own:
            verdict[index] = (False, "off the page")
        elif at_edge(box, width) and own < limits["edge_width"] * (right - left):
            verdict[index] = (False, "cut off at the edge")
    return verdict


def kept(cards: list[dict], page: dict, limits: dict | None = None) -> list[bool]:
    return [keep for keep, _ in judge(cards, page, limits)]


# A learned decision can take the place of the limits later: anything with the same call as
# `kept` (cards, page -> [bool]) can be used here.
