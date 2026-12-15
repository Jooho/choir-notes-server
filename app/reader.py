"""Run the recognition engine, reading a choir page with a piano part the right way.

The engine is started through this file for every photo. It looks at how the staves
of the page are joined (see layout.py). For a hymn page, or any page that is not
clearly a choir piece with piano, nothing is changed: the engine does what it always
did. For a choir page with piano, this file takes over two of the engine's steps:

  - which staves belong together: decided by layout.py instead of the engine;
  - what is read: the sung staves go into the .musicxml, and nothing else does. Where a
    system shows the piano alone, its upper staff gives the number of measures, and the
    choir gets a whole-measure rest for each;
  - the piano's two staves are read as well and written to a file of their own,
    <image>.piano.musicxml: two parts, the upper staff (right hand) and the lower staff
    (left hand), with the same lines of music as the sung parts and whole-measure rests
    where a system has no piano. The .musicxml is the same with or without it.
    CHOIR_READ_PIANO=0 turns the piano off: then the page is read as it was before.

Next to the .musicxml it then leaves a .layout.json that says what was found, so that
the words can be put under the right staff afterwards.

For a page it leaves to the engine it writes a .layout.json too, of kind "plain": where
the staves lie and how they are joined. main.py uses it only to tell a piano piece
with no singers from a hymn (see piano_solo in layout.py).

Usage: python reader.py <image> [engine options]
"""
import json
import os
import sys

import cv2
import numpy as np

import homr.main as engine
from homr import brace_dot_detection as joins_of
from homr.model import MultiStaff, Staff
from homr.staff_parsing import _clean_up_voice, parse_staff_image
from homr.staff_regions import StaffRegions
from homr.transformer.vocabulary import EncodedSymbol

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from layout import slots_of, systems_of  # noqa: E402
import page as pages  # noqa: E402
import staffjudge  # noqa: E402

# The piano under the choir is read too, unless this is set to 0 (a switch for safety:
# reading it takes about as long again as reading the sung staves).
READ_PIANO = os.environ.get("CHOIR_READ_PIANO", "1") != "0"

_page: dict = {}
# For a page that is left to the engine: its staves from the top down and how they are joined.
_seen: dict = {}


def _lines_across(picture, upper, lower) -> list[float]:
    """Where a drawn line runs all the way from one staff down to the next (0 = left end, 1 = right).

    The engine finds such lines most of the time, not always (a thin line at the left edge is
    easily lost), so the picture is asked directly: in the strip between the two staves, which
    columns are ink from top to bottom? Only lines that join staves are: the line at the left
    end of a system, and barlines that run through. Stems, slurs and words never fill the strip.
    """
    if picture is None:
        return []
    grey = picture if picture.ndim == 2 else cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    height, width = grey.shape[:2]
    unit = float(upper.average_unit_size)
    # From the outermost ends: a staff is sometimes found only in part, and its system's line lies beyond it.
    start, end = min(upper.min_x, lower.min_x), max(upper.max_x, lower.max_x)
    left, right = int(start - unit), int(end + unit)
    left, right = max(left, 0), min(right, width)
    if right - left < 10 * unit:
        return []
    paper = float(np.percentile(grey, 80))
    ink = grey < paper * 0.75
    reach = max(1, int(round(0.2 * unit)))  # a line may lean a little on a photo
    span = max(end - start, 1.0)
    columns = np.arange(left, right)
    # The lower edge of the upper staff and the upper edge of the lower one, at every column.
    tops = np.interp(columns, [p.x for p in upper.grid], [max(p.y) for p in upper.grid])
    bottoms = np.interp(columns, [p.x for p in lower.grid], [min(p.y) for p in lower.grid])
    full = []
    for x, top, bottom in zip(columns, tops, bottoms):
        top, bottom = max(int(round(top)) + 1, 0), min(int(round(bottom)), height)
        if bottom - top < unit:
            continue
        strip = ink[top:bottom, max(0, x - reach):min(width, x + reach + 1)]
        if strip.any(axis=1).mean() >= 0.95:
            full.append(int(x))
    places, last = [], None
    for x in full:  # neighbouring columns are one line
        if last is None or x - last > 2 * reach + 2:
            places.append([x, x])
        else:
            places[-1][1] = x
        last = x
    return [round(float(((a + b) / 2 - start) / span), 3) for a, b in places]


def _drawn_between(picture, upper, lower, x: float) -> bool:
    """Is anything drawn at `x` most of the way down from one staff to the next? A line, a brace or
    a bracket that joins two staves is; where the engine only believed it saw one (a system's line
    that ends at the upper staff, taken to run on to a lone staff below) the paper there is empty.
    True when the picture cannot tell."""
    if picture is None:
        return True
    grey = picture if picture.ndim == 2 else cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    height, width = grey.shape[:2]
    unit = float(upper.average_unit_size)
    reach = max(2, int(round(1.5 * unit)))  # a brace bulges; a line may lean
    left, right = max(0, int(x) - reach), min(width, int(x) + reach + 1)
    top = int(round(float(np.interp(x, [p.x for p in upper.grid], [max(p.y) for p in upper.grid])))) + 1
    bottom = int(round(float(np.interp(x, [p.x for p in lower.grid], [min(p.y) for p in lower.grid]))))
    top, bottom = max(top, 0), min(bottom, height)
    if right - left < 2 or bottom - top < unit:
        return True
    # A thin line on a small photo is only a little darker than the paper, and it may lean: the
    # darkest narrow run of columns counts. A clef's tail or a word under the staff fills a small
    # part of the way down, never most of it.
    paper = float(np.percentile(grey, 80))
    ink = grey[top:bottom, left:right] < paper * 0.9
    narrow = max(2, int(round(0.6 * unit)))
    drawn = max(float(ink[:, start:start + narrow].any(axis=1).mean()) for start in range(0, max(1, ink.shape[1] - narrow + 1)))
    if os.environ.get("CHOIR_SHOW_JOINS"):
        engine.eprint("layout: drawn between", round(x), round(drawn, 2))
    return drawn >= 0.5


def _joins(staffs, brace_dot, picture=None) -> list[list[float]]:
    """For each pair of neighbouring staves: where along the staff they are joined (0 left, 1 right)."""
    marks = [joins_of._trim_symbol_to_core_span(mark) for mark in brace_dot]
    tall = joins_of._filter_for_tall_elements(marks, staffs)
    result = []
    for upper, lower in zip(staffs, staffs[1:]):
        start = min(upper.min_x, lower.min_x)
        width = max(max(upper.max_x, lower.max_x) - start, 1.0)
        found = joins_of._get_connections_between_staffs(upper, lower, tall)
        places = [round(float((mark.center[0] - start) / width), 3) for mark in found
                  if _drawn_between(picture, upper, lower, float(mark.center[0]))]
        for place in _lines_across(picture, upper, lower):
            if all(abs(place - other) > 0.02 for other in places):
                places.append(place)
        result.append(sorted(places))
    return result


def _gray(picture):
    if picture is None:
        return None
    return picture if picture.ndim == 2 else cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)


def _ink(staff, grey, paper: float) -> float | None:
    """How dark the lines of a staff are: the darkest pixel on each line, over the paper's brightness."""
    height, width = grey.shape[:2]
    values = []
    for point in staff.grid[::3]:
        x = int(round(point.x))
        if not 0 <= x < width:
            continue
        for y in point.y:
            y = int(round(y))
            column = grey[max(0, y - 2):min(height, y + 3), x]
            if column.size:
                values.append(int(column.min()))
    return float(np.median(values)) / paper if values and paper > 0 else None


def _trimmed(staff, low: float, high: float):
    """The staff cut back to the columns from low to high; None when nothing of it is left there."""
    grid = [point for point in staff.grid if low <= point.x <= high]
    if len(grid) == len(staff.grid):
        return staff
    if len(grid) < 2 or grid[-1].x - grid[0].x < 10 * staff.average_unit_size:
        return None
    cut = Staff(grid)
    cut.symbols = [symbol for symbol in staff.symbols if low <= symbol.center[0] <= high]
    cut.is_grandstaff = staff.is_grandstaff
    return cut


def _page_columns(grey) -> tuple[float, float]:
    """The columns of the page itself: where the paper turns darker towards the neighbouring page
    or the table (see page.page_bounds)."""
    height, width = grey.shape[:2]
    scale = min(1.0, 1000 / max(height, width))
    small = cv2.resize(grey, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else grey
    rows = small.shape[0]
    profile = np.percentile(small[int(rows * 0.15):int(rows * 0.85)], 75, axis=0)
    left, right = pages.page_bounds([float(value) for value in profile])
    return left / scale, right / scale


def _crosses_edge(grey, staff, left_side: bool) -> bool:
    """Does this staff really run on over the edge of the page at its own height? The edge of an open
    book leans in a photo, and beside the fold the page lies in shadow, so the column where the paper
    "turns darker" (see _page_columns) can lie well inside the page, right of where its staves begin
    (the clefs and the line that joins the staves were then cut off, and every staff was read as a
    line of its own). At the height of the staff the fold or the edge is the
    darkest column just outside that place: only a staff that reaches well beyond it has run on."""
    height, width = grey.shape[:2]
    size = max(float(staff.max_y - staff.min_y), 1.0)
    top, bottom = int(max(0, staff.min_y - 3 * size)), int(min(height, staff.max_y + 3 * size))
    if bottom - top < 4:
        return True
    scale = min(1.0, 1000 / max(height, width))
    band = grey[top:bottom]
    small = cv2.resize(band, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else band
    profile = np.percentile(small, 75, axis=0)
    left, right = pages.page_bounds([float(value) for value in profile])
    count = len(profile)
    reach = max(3, int(0.12 * count))
    unit = float(staff.average_unit_size)
    if left_side:
        if left <= 0:
            return False  # at this height the paper goes on to the edge of the photo
        start = max(0, left - reach)
        beside = profile[start:left + 1]
        at = int(np.argmin(beside))
        # (A fold is a dark valley; where the paper beside the page is evenly darker, the edge is the bound itself.)
        fold = (start + at if beside[at] < 0.92 * float(np.median(beside)) else left) / scale
        if os.environ.get("CHOIR_SHOW_JOINS"):
            engine.eprint("layout: left edge at staff", round(staff.min_y), "bound", round(left / scale), "fold", round(fold), "staff begins", round(staff.min_x))
        return staff.min_x < fold - 4 * unit
    if right >= count:
        return False
    end = min(count, right + reach)
    beside = profile[right - 1:end]
    at = int(np.argmin(beside))
    fold = (right - 1 + at if beside[at] < 0.92 * float(np.median(beside)) else right) / scale
    return staff.max_x > fold + 4 * unit


def _card(staff, grey, page_paper: float | None = None) -> dict:
    """What staffjudge.py decides on for one staff: plain numbers (see CARD_FIELDS there)."""
    height, width = grey.shape[:2]
    size = max(float(staff.max_y - staff.min_y), 1.0)
    # The paper around this staff, not over the whole photo: a page lit unevenly (its lower half in
    # shadow) has faint real staves there, and the back of the page shows through in its light.
    top, bottom = int(max(0, staff.min_y - 2 * size)), int(min(height, staff.max_y + 2 * size))
    left, right = int(max(0, staff.min_x)), int(min(width, staff.max_x + 1))
    around = grey[top:bottom, left:right]
    paper = float(np.percentile(around, 90)) if around.size else float(np.percentile(grey, 90))
    unit = float(staff.average_unit_size)
    bars = 0
    try:
        columns = np.arange(left, right)
        tops = np.interp(columns, [p.x for p in staff.grid], [min(p.y) for p in staff.grid]) - top
        bottoms = np.interp(columns, [p.x for p in staff.grid], [max(p.y) for p in staff.grid]) - top
        ink = grey[top:bottom] < paper * 0.75
        bars = len(pages.barlines(ink, tops, bottoms, columns, unit))
    except Exception:  # a staff whose barlines cannot be looked for has none
        bars = 0
    try:
        notes = len(staff.get_notes())
    except Exception:
        notes = 0
    darkness = _ink(staff, grey, paper)
    # Against the paper of the whole photo, as the staves were judged before 1.1.14: kept on the card
    # to compare with, not used by the judge.
    overall = _ink(staff, grey, page_paper) if page_paper else None
    return {"x0": round(float(staff.min_x), 1), "x1": round(float(staff.max_x), 1), "top": round(float(staff.min_y), 1),
            "bottom": round(float(staff.max_y), 1), "unit": round(unit, 2),
            "ink": None if darkness is None else round(darkness, 3), "bars": bars, "notes": notes,
            "ink_page": None if overall is None else round(overall, 3)}


def _note_cards(cards, verdict, grey) -> None:
    """For saving cases: the cards of this page
    are written to the file CHOIR_STAFF_CARDS names, and with CHOIR_STAFF_CARDS_ONLY=1 the reading
    stops there. Numbers only; nothing of the picture."""
    target = os.environ.get("CHOIR_STAFF_CARDS")
    if not target:
        return
    with open(target, "w", encoding="utf-8") as out:
        json.dump({"page": {"width": int(grey.shape[1]), "height": int(grey.shape[0])}, "cards": cards,
                   "verdict": [{"keep": keep, "why": why} for keep, why in verdict]}, out)
    if os.environ.get("CHOIR_STAFF_CARDS_ONLY") == "1":
        raise SystemExit(0)


def _clean(ordered, picture):
    """The staves of the page itself (see page.py and staffjudge.py): without the back of the page
    showing through, a shadow or a scrap taken for a staff, slices of the neighbouring page, and cut
    back where the engine ran a staff on into it."""
    grey = _gray(picture)
    if grey is None or not ordered:
        return ordered, False
    page_paper = float(np.percentile(grey, 90))
    cards = [_card(staff, grey, page_paper) for staff in ordered]
    page_size = {"width": int(grey.shape[1]), "height": int(grey.shape[0])}
    verdict = staffjudge.judge(cards, page_size)
    _note_cards(cards, verdict, grey)
    if len(ordered) < 2:
        return ordered, False
    kept = [staff for staff, (keep, _) in zip(ordered, verdict) if keep]
    dropped = [why for keep, why in verdict if not keep]
    boxes = [{"x0": float(staff.min_x), "x1": float(staff.max_x), "y": (staff.min_y + staff.max_y) / 2} for staff in kept]
    column = pages.main_column(boxes)
    width = grey.shape[1]
    # A staff the engine ran on over the edge of the page into the neighbouring one is cut back at the
    # page's edge (the paper turns darker there). A staff that merely is longer than the others, on a
    # page whose paper goes on, is left as it is.
    left, right = _page_columns(grey)
    if kept and (left > 0 or right < width):
        unit = float(np.median([staff.average_unit_size for staff in kept]))
        low = left + 0.5 * unit if left > 0 else float("-inf")
        high = right - 0.5 * unit if right < width else float("inf")
        cut_back = []
        for staff in kept:
            # (Only a staff that reaches beyond the fold or the edge at its own height: see _crosses_edge.)
            over_left = staff.min_x < low - unit and _crosses_edge(grey, staff, True)
            over_right = staff.max_x > high + unit and _crosses_edge(grey, staff, False)
            if over_left or over_right:
                # Its lines begin and end where those of the other staves do: no further than that.
                if column is not None:
                    begin, end = pages.column_at(column, (staff.min_y + staff.max_y) / 2)
                    staff = _trimmed(staff, max(low, begin - 1.5 * unit) if over_left else float("-inf"),
                                     min(high, end + 1.5 * unit) if over_right else float("inf"))
                else:
                    staff = _trimmed(staff, low if over_left else float("-inf"), high if over_right else float("inf"))
            if staff is not None:
                cut_back.append(staff)
        kept = cut_back
    changed = len(kept) != len(ordered) or any(a is not b for a, b in zip(kept, ordered))
    if changed and os.environ.get("CHOIR_SHOW_JOINS"):
        engine.eprint("layout: staves kept", [(round(s.min_x), round(s.max_x), round(s.min_y)) for s in kept],
                      "of", [(round(s.min_x), round(s.max_x), round(s.min_y)) for s in ordered])
    if changed:
        engine.eprint("layout: kept", len(kept), "of", len(ordered), "staves (dropped:", ", ".join(dropped) or "none", ")")
    return kept, changed


def _staff_bars(staff, ink) -> list[float]:
    columns = np.arange(int(staff.min_x), int(staff.max_x) + 1)
    tops = np.interp(columns, [p.x for p in staff.grid], [min(p.y) for p in staff.grid])
    bottoms = np.interp(columns, [p.x for p in staff.grid], [max(p.y) for p in staff.grid])
    return pages.barlines(ink, tops, bottoms, columns, float(staff.average_unit_size))


def _words(image_path: str) -> list[dict]:
    """The lines of text main.py read off this picture (the names printed beside the staves are
    among them), in the picture's own coordinates; [] when there are none."""
    try:
        with open(os.path.splitext(image_path)[0] + ".words.json", encoding="utf-8") as source:
            words = json.load(source)
        return [word for word in words if isinstance(word, dict) and {"text", "left", "right", "top", "bottom"} <= word.keys()]
    except (OSError, ValueError):
        return []


def _hymn(ordered, found, picture, cleaned: bool):
    """The systems of a hymnal page, when the engine's own grouping would get them wrong (see page.py):
    staves stacked without a brace, a descant, systems of different sizes. None to leave it to the engine."""
    grey = _gray(picture)
    if grey is None or len(ordered) < 2 or found is None:
        return None
    paper = float(np.percentile(grey, 80))
    ink = grey < paper * 0.75
    bars = [_staff_bars(staff, ink) for staff in ordered]
    to_input = _mapping.get("to_input")
    boxes = []
    for staff in ordered:
        if to_input is not None:
            box = _box(staff, to_input)
            boxes.append({"x0": box["x0"], "x1": box["x1"], "top": min(box["top0"], box["top1"]),
                          "bottom": max(box["bottom0"], box["bottom1"])})
        else:
            boxes.append({"x0": staff.min_x, "x1": staff.max_x, "top": staff.min_y, "bottom": staff.max_y})
    labels = pages.labels_of(boxes, _words(_mapping.get("image", ""))) if to_input is not None else [[] for _ in ordered]
    _named["men"] = pages.lone_men(boxes, _words(_mapping.get("image", ""))) if to_input is not None else None
    described = []
    folded = False
    for index, staff in enumerate(ordered):
        joins = found[index] if index < len(found) else []
        below = ordered[index + 1] if index + 1 < len(ordered) else None
        start = min(staff.min_x, below.min_x) if below is not None else staff.min_x
        end = min(staff.max_x, below.max_x) if below is not None else staff.max_x
        unit = float(staff.average_unit_size)
        if below is not None:
            span = max(max(staff.max_x, below.max_x) - start, 1.0)
            places = [start + place * span for place in joins]
            # Joined at the very left end (the system's line, brace or bracket), or by barlines running through.
            first = max(staff.min_x, below.min_x)
            joined = any(first - 3 * unit <= x <= first + 1.5 * unit for x in places) \
                or sum(1 for x in places if x > first + 3 * unit) >= 2
            # (Not what runs down beside two lines of music whose barlines stand at other places: the fold.
            # Barlines that run through both staves settle it the other way: one system, whatever the
            # barlines found on each staff alone seem to say. A piano piece from a PDF had its first
            # two staves taken apart, 24 measures for 20.)
            through = sum(1 for x in places if x > first + 3 * unit)
            if joined and not through and pages.apart(bars[index], bars[index + 1], unit, start, end):
                joined = False
                folded = True
        else:
            joined = False
        described.append({
            "joined": joined,
            "aligned": below is not None and pages.aligned(bars[index], bars[index + 1], float(staff.average_unit_size),
                                                           start, end),
            "labels": labels[index],
            "gap": (max(below.min_y - staff.max_y, 0.0) / max(staff.max_y - staff.min_y, 1.0)) if below is not None else None,
        })
    if os.environ.get("CHOIR_SHOW_JOINS"):
        engine.eprint("layout: staves", [(d["joined"], d["aligned"], d["gap"] and round(d["gap"], 2), d["labels"], [round(b) for b in bars[i]]) for i, d in enumerate(described)])
    plan = pages.plan(described)
    regrouped = any(pages._aligned_link(described, index) and not d["joined"] for index, d in enumerate(described))
    named = plan["voices"] == "parts"
    if not plan["systems"] or plan["slots"] > 4 or plan["slots"] < 1:
        return None
    if plan["uniform"] and not regrouped and not named:
        # The engine groups such a page well: left to it, as always, unless it splits up what is
        # joined (see _group).
        return {**plan, "engine": True, "folded": folded}
    engine.eprint("layout: hymnal page,", plan["voices"], [len(s["sung"]) for s in plan["systems"]],
                  "descant dropped" if plan["descant"] else "")
    return plan


def _group(debug, staffs, brace_dot):
    ordered = sorted(staffs, key=lambda staff: staff.min_y)
    picture = getattr(debug, 'original_image', None)
    cleaned = False
    try:
        ordered, cleaned = _clean(ordered, picture)
    except Exception as error:  # the page is then read with every staff the engine found
        engine.eprint("layout: staves could not be cleaned:", error)
    if not ordered:
        ordered, cleaned = sorted(staffs, key=lambda staff: staff.min_y), False
    try:
        _page.clear()
        found = _joins(ordered, brace_dot, picture)
        systems = systems_of(found)
    except Exception as error:  # the page is then read as it always was
        engine.eprint("layout: could not be decided:", error)
        systems, found = None, None
    if os.environ.get("CHOIR_SHOW_JOINS"):
        engine.eprint("layout: joins", found)
    if systems is None:
        try:
            hymn = _hymn(ordered, found, picture, cleaned)
        except Exception as error:  # the page is left to the engine
            engine.eprint("layout: hymnal page could not be decided:", error)
            hymn = None
        if hymn is not None and hymn.get("engine"):
            grouped = _engine_group(debug, ordered if cleaned else staffs, brace_dot)
            if os.environ.get("CHOIR_SHOW_JOINS"):
                engine.eprint("layout: plan", [len(system["staves"]) for system in hymn["systems"]], hymn.get("folded"),
                              "engine", [len(group.staffs) for group in grouped])
            if not _splits_joined(hymn, grouped) and not _joins_apart(hymn, grouped):
                _seen.clear()
                if found is not None:
                    _seen.update(staffs=ordered, joins=found)
                return grouped
            engine.eprint("layout: the engine split up joined staves", [len(group.staffs) for group in grouped],
                          "; the joins are followed:", [len(system["staves"]) for system in hymn["systems"]])
        if hymn is not None:
            _page["kind"] = "hymn"
            _page["staffs"] = ordered
            _page["plan"] = hymn
            return [MultiStaff([ordered[index] for index in system["sung"]], []) for system in hymn["systems"]]
        # Not a choir page with piano. What was seen is still noted: whether this is a piano
        # piece with no singers is decided later, when the notes and the words are known too.
        _seen.clear()
        if found is not None:
            _seen.update(staffs=ordered, joins=found)
        return _engine_group(debug, ordered if cleaned else staffs, brace_dot)
    engine.eprint("layout: choir with piano,", [(len(s["sung"]), len(s["piano"])) for s in systems])
    _page["staffs"] = ordered
    _page["systems"] = systems
    return [MultiStaff([ordered[index] for index in system["staves"]], []) for system in systems]


def _splits_joined(plan: dict, grouped) -> bool:
    """Whether the engine's own grouping cut up systems whose staves are joined at their left end:
    the plan has systems of two or more staves throughout, and the engine made more, smaller ones
    (it missed the braces; seen on a hymnal page with the neighbouring page at its edge)."""
    want = [len(system["staves"]) for system in plan["systems"]]
    sizes = [len(group.staffs) for group in grouped]
    return len(want) >= 2 and min(want) >= 2 and len(sizes) > len(want) and min(sizes) < min(want)


def _joins_apart(plan: dict, grouped) -> bool:
    """Whether the engine's own grouping put together lines of music that only the fold of the book
    seems to join (see page.apart), or lost some of them: it made other systems than the plan has."""
    want = [len(system["staves"]) for system in plan["systems"]]
    sizes = [len(group.staffs) for group in grouped]
    return bool(plan.get("folded")) and sizes != want


def _repair(debug, multi_staffs):
    return multi_staffs if _page else _engine_repair(debug, multi_staffs)


def _clef(symbols) -> str:
    for symbol in symbols:
        if symbol.rhythm.startswith("clef"):
            return symbol.rhythm
    return ""


def _is_bass(symbols) -> bool:
    return _clef(symbols).startswith("clef_F")


def _silent(like, clef: str) -> list:
    """Whole-measure rests for a sung staff that a system does not show: one for each measure
    of the staff it is modelled on, with that staff's barlines, key and time signatures."""
    result = [EncodedSymbol(clef)]
    in_measure = False
    for symbol in like:
        rhythm = symbol.rhythm
        if rhythm.startswith(("keySignature", "timeSignature")):
            result.append(EncodedSymbol(rhythm))
        elif rhythm.startswith(("note", "rest")) and not in_measure:
            result.append(EncodedSymbol("measureRest", position="upper"))
            in_measure = True
        elif "barline" in rhythm or "repeat" in rhythm:
            result.append(EncodedSymbol(rhythm))
            in_measure = False
    return result


def _measures(symbols) -> int:
    count, open_measure = 0, False
    for symbol in symbols:
        rhythm = symbol.rhythm
        if "barline" in rhythm or "repeat" in rhythm:
            count += 1 if open_measure else 0
            open_measure = False
        elif rhythm.startswith(("note", "rest", "measureRest")):
            open_measure = True
    return count + (1 if open_measure else 0)


def _box(staff, to_input) -> dict:
    """Where a staff lies in the photo that was sent: its outer lines at both ends."""
    left, right = staff.grid[0], staff.grid[-1]
    points = {
        "left": to_input((left.x, left.y[0])), "leftBottom": to_input((left.x, left.y[-1])),
        "right": to_input((right.x, right.y[0])), "rightBottom": to_input((right.x, right.y[-1])),
    }
    box = {
        "x0": round(float(points["left"][0]), 1), "x1": round(float(points["right"][0]), 1),
        "top0": round(float(points["left"][1]), 1), "bottom0": round(float(points["leftBottom"][1]), 1),
        "top1": round(float(points["right"][1]), 1), "bottom1": round(float(points["rightBottom"][1]), 1),
    }
    try:
        # How the staff runs between its ends: [x, top line, bottom line] at some twenty places. A
        # page of an open book bends towards the fold, and the words under the staff bend with it.
        step = max(1, len(staff.grid) // 20)
        curve = []
        for point in list(staff.grid[::step]) + [right]:
            top, bottom = to_input((point.x, point.y[0])), to_input((point.x, point.y[-1]))
            curve.append([round(float(top[0]), 1), round(float(top[1]), 1), round(float(bottom[1]), 1)])
        if len(curve) >= 3:
            box["curve"] = curve
    except Exception:  # the ends alone are enough for everything else
        pass
    return box


def _without_empty_measures(symbols) -> list:
    """A line of one staff without the measures that hold nothing (a barline straight after a
    barline: seen at the end of a first ending, read on one staff of a system and not on the other)."""
    result, since_bar, seen_bar = [], True, False
    for symbol in symbols:
        rhythm = symbol.rhythm
        if "barline" in rhythm or "repeat" in rhythm:
            if rhythm == "barline" and seen_bar and not since_bar:
                continue  # repeat signs stay: they matter to the reading even with nothing between
            seen_bar, since_bar = True, False
        elif rhythm.startswith(("note", "rest", "measureRest")):
            since_bar = True
        result.append(symbol)
    return result


def _split_stacked(plan: dict, readings: list[dict]) -> tuple[dict, list[dict]]:
    """Two systems taken for one: on a page whose systems are each a treble and a bass staff, a
    "system" of four staves that read treble, bass, treble, bass is two of them, one above the other
    (a slur or a bracket at the left end looked like a join; seen on a small screenshot). Split back."""
    systems = plan["systems"]
    sizes = [len(system["sung"]) for system in systems]
    if len(systems) < 2 or 4 not in sizes or any(size not in (2, 4) for size in sizes) or sizes.count(2) < 1:
        return plan, readings

    def pattern(system, read):
        return [bool(read.get(index)) and _is_bass(read[index]) for index in system["sung"]]

    if any(pattern(system, read) != [False, True] for system, read in zip(systems, readings) if len(system["sung"]) == 2):
        return plan, readings
    if any(system["staves"] != system["sung"] or system.get("roles") for system in systems if len(system["sung"]) == 4):
        return plan, readings
    if any(pattern(system, read) != [False, True, False, True] for system, read in zip(systems, readings) if len(system["sung"]) == 4):
        return plan, readings
    new_systems, new_readings = [], []
    for system, read in zip(systems, readings):
        if len(system["sung"]) == 4:
            for half in (system["sung"][:2], system["sung"][2:]):
                new_systems.append({"staves": list(half), "sung": list(half), "roles": {}})
                new_readings.append({index: read[index] for index in half})
        else:
            new_systems.append(system)
            new_readings.append(read)
    engine.eprint("layout: a system of four staves is two systems of a treble and a bass staff; split")
    return {**plan, "systems": new_systems, "slots": 2, "voices": "choir", "uniform": True}, new_readings


def _read_hymn(debug, image, config, page_to_input_image):
    """A hymnal page as page.py planned it: each sung staff read on its own and put in its voice
    slot; a slot a system does not show rests for as many measures as the system has.

    Every staff is read first: only then is it known whether the page has a bass staff at all.
    A page with one (a choir on a treble and a bass staff) may show the melody of the verses with
    an unlabelled descant over it: two treble staves and no bass, the upper one is dropped. A page
    without one is never taken for a choir: two treble staves are a melody and a harmony there."""
    staffs, plan = _page["staffs"], _page["plan"]
    regions = StaffRegions([MultiStaff(staffs, [])])
    slots = plan["slots"]
    readings = []
    number = 0
    for system in plan["systems"]:
        read = {}
        for index in system["sung"]:
            read[index] = parse_staff_image(debug, number, staffs[index], image, regions, config, page_to_input_image)
            number += 1
        readings.append(read)
    plan, readings = _split_stacked(plan, readings)
    slots = plan["slots"]
    has_bass = any(_is_bass(line) for read in readings for line in read.values() if line)
    voices_kind = plan["voices"]
    if voices_kind == "choir" and not has_bass:
        voices_kind = "parts"
    default_clefs = ["clef_G2"] * slots
    if voices_kind == "choir" and slots >= 2:
        default_clefs[-1] = "clef_F4"
    voices: list[list] = [[] for _ in range(slots)]
    report = []
    for system, read in zip(plan["systems"], readings):
        sung = [index for index in system["sung"] if read.get(index)]
        if not sung:
            continue  # nothing could be read here: the system is left out for every voice
        roles = system.get("roles") or {}
        bass = [_is_bass(read[index]) for index in sung]
        dropped = []
        if voices_kind == "choir" and slots == 2 and len(sung) == 2 and not any(bass) \
                and roles.get(sung[0]) not in ("melody", "harmony", "upper"):
            # Two treble staves on a page whose choir sings from a treble and a bass staff: the
            # verses' melody with a descant over it (seen unlabelled at the top of a page).
            engine.eprint("layout: a descant over the melody, dropped")
            dropped, sung, bass = sung[:1], sung[1:], bass[1:]
        places = pages.slot_places({"sung": sung, "roles": roles}, slots, bass)
        lines: list = [None] * slots
        for place, index in zip(places, sung):
            lines[place] = _without_empty_measures(read[index]) if len(sung) > 1 else read[index]
        shown = next(line for line in lines if line)
        for place in range(slots):
            if lines[place] is None:
                lines[place] = _silent(shown, _clef(voices[place]) or default_clefs[place])
            voices[place].extend(lines[place])
            voices[place].append(EncodedSymbol("newline"))
        gone = [index for index in system["staves"] if index not in sung]
        report.append({
            "measures": _measures(shown),
            # How many measures each sung staff was read with: staves of one line must agree (a
            # barline missed on one of them shows here; see oddities.merged_measure).
            "counts": [_measures(lines[place]) for place in places],
            "places": places,
            "roles": [roles.get(index) for index in sung],
            # On a choir page, a system with the melody alone: only the soprano sings it.
            "melody": voices_kind == "choir" and len(sung) == 1 and places == [0],
            "descant": bool(gone),
            "sung": [{"slot": place, **_box(staffs[index], page_to_input_image)} for place, index in zip(places, sung)],
            # Staves not sung (a descant): the words printed with them are not the song's.
            "dropped": [_box(staffs[index], page_to_input_image) for index in gone],
        })
    _page["report"] = {"kind": "hymn", "slots": slots, "voices": voices_kind,
                       "descant": any(system["descant"] for system in report), "systems": report,
                       # The one men's voice the page names ("Tenor" and no bass), where it names just one.
                       **({"men": _named["men"]} if _named.get("men") else {})}
    return [_clean_up_voice(voice) for voice in voices]


def _read(debug, multi_staffs, image, selected_staff=-1, config=None, page_to_input_image=None, **more):
    if _page.get("kind") == "hymn":
        return _read_hymn(debug, image, config, page_to_input_image)
    if not _page:
        try:
            if _seen and page_to_input_image is not None:
                _seen["report"] = {"kind": "plain", "joins": _seen["joins"],
                                   "staves": [_box(staff, page_to_input_image) for staff in _seen["staffs"]]}
        except Exception as error:  # only a note beside the result: the page is read all the same
            engine.eprint("layout: staves could not be noted:", error)
        return _engine_read(debug, multi_staffs, image, selected_staff=selected_staff, config=config,
                            page_to_input_image=page_to_input_image, **more)
    staffs, systems = _page["staffs"], _page["systems"]
    regions = StaffRegions([MultiStaff(staffs, [])])  # every staff of the page: a cut-out stops at its neighbours
    slots = slots_of(systems)
    default_clefs = ["clef_G2"] * slots
    if slots >= 2:
        default_clefs[-1] = "clef_F4"
    voices: list[list] = [[] for _ in range(slots)]
    hands: list[list] = [[], []]  # the piano: its upper staff and its lower staff
    hands_read = 0
    report = []
    number = 0
    for system in systems:
        read = {}
        for index in system["sung"] or system["piano"][:1]:
            read[index] = parse_staff_image(debug, number, staffs[index], image, regions, config, page_to_input_image)
            number += 1
        lines: list = [None] * slots
        sung = [index for index in system["sung"] if read.get(index)]
        if len(sung) == slots:
            places = list(range(slots))
        elif slots == 2 and len(sung) == 1:
            places = [1 if _is_bass(read[sung[0]]) else 0]  # one staff of two: the clef says which
        else:
            places = list(range(len(sung)))  # fewer staves than the piece has: from the top down
        for place, index in zip(places, sung):
            lines[place] = read[index]
        shown = next((line for line in lines if line), None) or next(iter(read.values()), [])
        for place in range(slots):
            if lines[place] is None:
                lines[place] = _silent(shown, _clef(voices[place]) or default_clefs[place])
        for place in range(slots):
            voices[place].extend(lines[place])
            voices[place].append(EncodedSymbol("newline"))
        if READ_PIANO:
            # After everything the choir needs, so that the sung parts come out the same as without it.
            for hand in range(2):
                line = None
                index = system["piano"][hand] if hand < len(system["piano"]) else None
                if index is not None:
                    try:
                        if index not in read:
                            read[index] = parse_staff_image(debug, number, staffs[index], image, regions, config, page_to_input_image)
                            number += 1
                        line = read[index] or None
                    except Exception as error:  # the piano is an extra: the page is still read
                        engine.eprint("layout: a piano staff could not be read:", error)
                hands_read += 1 if line else 0
                # No piano in this system (or it could not be read): it rests for as many measures as the choir has.
                hands[hand].extend(line or _silent(shown, _clef(hands[hand]) or ("clef_G2", "clef_F4")[hand]))
                hands[hand].append(EncodedSymbol("newline"))
        report.append({
            "measures": _measures(lines[0]),
            "sung": [{"slot": place, **_box(staffs[index], page_to_input_image)} for place, index in zip(places, sung)],
            "piano": [_box(staffs[index], page_to_input_image) for index in system["piano"]],
        })
    _page["report"] = {"kind": "choir", "slots": slots, "systems": report}
    if hands_read:
        try:
            _page["hands"] = [_clean_up_voice(hand) for hand in hands]
        except Exception as error:
            engine.eprint("layout: the piano could not be put together:", error)
    return [_clean_up_voice(voice) for voice in voices]


def _write(args, staffs, title):
    """The engine's last step, writing the .musicxml. The piano's two staves are written the
    same way, but kept apart: they go to a file of their own once the engine is done."""
    if _page.get("hands"):
        try:
            _page["piano_xml"] = _engine_write(args, _page["hands"], "")
        except Exception as error:
            engine.eprint("layout: the piano could not be written:", error)
    written = _engine_write(args, staffs, title)
    if not _page.get("hands"):  # the piano's measures are counted beside the choir's: left as they are
        try:
            _without_empty_start(written)
        except Exception as error:
            engine.eprint("layout: the first measure was left as it is:", error)
    return written


def _without_empty_start(score) -> bool:
    """Takes away a first measure that holds nothing in any part. A line that begins with a repeat
    sign right after the time signature is written by the engine as a measure of its own with only
    the clef, key and time in it, and every measure after it came one too late. What that measure
    says (clef, key, time) goes to the front of the measure after it. Returns whether it did."""
    root = score.getroot() if hasattr(score, "getroot") else score
    parts = [part.findall("measure") for part in root.iter("part")]
    if not parts or any(len(measures) < 2 or measures[0].find("note") is not None
                        or measures[0].find("forward") is not None for measures in parts):
        return False
    for part, measures in zip(root.iter("part"), parts):
        first, second = measures[0], measures[1]
        for place, child in enumerate(list(first)):
            second.insert(place, child)
        part.remove(first)
        for number, measure in enumerate(measures[1:], start=1):
            measure.set("number", str(number))
    return True


_named: dict = {}  # what the names printed at the staves say (kept apart from _page: that one being filled means a page was planned)
_mapping: dict = {}  # the picture being read, and how the engine's coordinates go back to it


def _load(image_path, *args, **kwargs):
    predictions, debug, to_input_image = _engine_load(image_path, *args, **kwargs)
    _mapping.update(image=image_path, to_input=to_input_image)
    return predictions, debug, to_input_image


_engine_load = engine.load_and_preprocess_predictions
engine.load_and_preprocess_predictions = _load
_engine_group = engine.find_braces_brackets_and_grand_staff_lines
_engine_repair = engine.repair_systems
_engine_read = engine.parse_staffs
_engine_write = engine.generate_xml
engine.find_braces_brackets_and_grand_staff_lines = _group
engine.repair_systems = _repair
engine.parse_staffs = _read
engine.generate_xml = _write

if __name__ == "__main__":
    image = next((arg for arg in sys.argv[1:] if not arg.startswith("-")), "")
    side = os.path.splitext(image)[0] + ".layout.json"
    piano = os.path.splitext(image)[0] + ".piano.musicxml"
    for old in (side, piano):
        if os.path.exists(old):
            os.remove(old)
    engine.main()
    if _page.get("piano_xml") is not None:
        try:
            engine.ET.ElementTree(_page["piano_xml"]).write(piano, encoding="unicode", xml_declaration=True)
        except Exception as error:  # the sung parts are written already and stay
            engine.eprint("layout: the piano could not be saved:", error)
            if os.path.exists(piano):
                os.remove(piano)
    report = _page.get("report") or _seen.get("report")
    if report:
        with open(side, "w", encoding="utf-8") as out:
            json.dump(report, out)
