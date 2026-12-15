"""How a photographed hymnal page is laid out: what of it is the song, and which staves are sung together.

A phone photo of a hymnal shows more than the page of the song. This module decides, from
what the engine and the text reader found, what belongs to the song:

  - staves that are not printed on this page: the back of the page showing through the
    paper (faint staves between the real ones), and slices of the neighbouring page at the
    left or right edge (a staff there is cut off by the photo's edge, or the engine runs a
    staff of this page on into it). They are dropped or cut back to the page's own column.
  - which staves are sung at the same time: staves stacked without a brace or bracket
    ("Melody" over "Harmony", "Descant" over "Melody", a descant over the choir's bracket)
    are one system all the same. Their barlines stand at the same places; the barlines of
    two lines of music one after the other do not.
  - which staves are sung: a descant (labelled so, or a lone staff above the choir's
    bracket) is dropped. The melody stays and is the soprano's.

It also finds the headings of the songs on a page (hymn number and title), for the quick
look the app takes before a page is read (POST /layout).

Nothing here knows the engine: it is given plain numbers and words, so it can be tested alone.
"""
from __future__ import annotations

import re
from statistics import median

# --- The page itself -------------------------------------------------------------------------

# A staff whose lines are this light (darkness of the lines compared with the paper, 1 = paper)
# is the back of the page showing through, when the real staves are much darker.
GHOST_INK = 0.85
GHOST_SHARE = 0.3


def ghosts(inks: list[float | None]) -> list[bool]:
    """Which staves are the back of the page showing through. `inks`: for each staff, how dark
    its lines are (the darkest pixel on the line over the paper's brightness; None: not known).
    Only a staff far lighter than the others counts: on a dim photo every staff is light."""
    known = [ink for ink in inks if ink is not None]
    if len(known) < 2:
        return [False] * len(inks)
    usual = median(known)
    return [ink is not None and ink > GHOST_INK and (1 - ink) < GHOST_SHARE * (1 - usual) for ink in inks]


def _line_through(points: list[tuple[float, float]]) -> tuple[float, float]:
    """x = a + b * y through points (y, x), robustly: the median of the slopes between every two
    points, so one staff that runs on into the neighbouring page does not pull it away."""
    slopes = sorted((x2 - x1) / (y2 - y1) for i, (y1, x1) in enumerate(points) for y2, x2 in points[i + 1:]
                    if abs(y2 - y1) > 1)
    slope = slopes[len(slopes) // 2] if len(points) >= 3 and slopes else 0.0
    slope = max(-0.15, min(0.15, slope))
    return median(x - slope * y for y, x in points), slope


def main_column(boxes: list[dict]) -> dict | None:
    """Where the staves of the page itself begin and end, over the staves that run most of the way
    across: a line for their left ends and one for their right ends, so a page photographed at an
    angle (its lower staves longer than its upper ones) is followed. `boxes`: x0, x1 and y (the
    staff's middle). None with fewer than two such staves."""
    if len(boxes) < 2:
        return None
    widest = max(box["x1"] - box["x0"] for box in boxes)
    full = [box for box in boxes if box["x1"] - box["x0"] >= 0.6 * widest]
    if len(full) < 2:
        return None
    return {"left": _line_through([(box.get("y", 0.0), box["x0"]) for box in full]),
            "right": _line_through([(box.get("y", 0.0), box["x1"]) for box in full])}


def column_at(column: dict, y: float) -> tuple[float, float]:
    """The left and right end of the page's staves at the height y."""
    (a, b), (c, d) = column["left"], column["right"]
    return a + b * y, c + d * y


def off_page(box: dict, column: dict | None, width: float) -> bool:
    """A staff that is not this page's: one that lies mostly outside the page's column of staves
    (a slice of the neighbouring page), or a short piece cut off by the edge of the photo."""
    if column is None:
        return False
    left, right = column_at(column, box.get("y", 0.0))
    own = max(box["x1"] - box["x0"], 1.0)
    inside = max(0.0, min(box["x1"], right) - max(box["x0"], left))
    if inside < 0.5 * own:
        return True
    return at_edge(box, width) and own < 0.35 * (right - left)


def at_edge(box: dict, width: float) -> bool:
    """Does a staff reach the left or right edge of the photo?"""
    return box["x0"] <= 0.02 * width or box["x1"] >= 0.98 * width


def kept_range(column: dict | None, unit: float, y: float = 0.0) -> tuple[float, float] | None:
    """How far a staff of this page at the height y may reach: the column of staves, with room at
    the left for a brace or bracket and the name of a part. A staff the engine ran on into the
    neighbouring page is cut back to this."""
    if column is None:
        return None
    left, right = column_at(column, y)
    return left - 6 * unit, right + 4 * unit


def page_bounds(profile: list[float]) -> tuple[int, int]:
    """The columns (left, right) of the page itself, from how bright the paper is in each column
    of the photo (one value per column). The neighbouring page curves away and lies in shadow,
    and the table is darker still: going out from the middle, the page ends where the paper
    turns clearly darker than the page just inside, and stays so."""
    count = len(profile)
    if count < 20:
        return 0, count
    middle = count // 2
    centre = sorted(profile[int(count * 0.35):int(count * 0.65)])
    level = centre[len(centre) // 2] or 1.0

    def walk(step: int) -> int:
        here, run, inside = middle, 0, level
        stop = max(2, count // 50)
        while 0 < here < count - 1:
            nxt = here + step
            value = profile[nxt]
            if value < 0.9 * inside:
                run += 1
                if run >= stop:
                    return nxt - step * (run - 1)
            else:
                run = 0
                inside = 0.97 * inside + 0.03 * value  # follows a page lit unevenly
            here = nxt
        return here

    return max(0, walk(-1)), min(count, walk(1) + 1)


# --- Barlines and systems ------------------------------------------------------------------------


def barlines(ink, tops, bottoms, xs, unit: float) -> list[float]:
    """Where barlines stand on one staff. `ink`: a 2-D numpy array of booleans (the photo, ink = True);
    `tops`, `bottoms`: the y of the staff's top and bottom line at each column in `xs`.

    A barline is ink from the top line to the bottom line and stops there. A stem is shorter or
    runs on beyond the staff; words and notes never fill the staff from line to line."""
    import numpy as np

    ink = np.asarray(ink, dtype=bool)
    height, width = ink.shape[:2]
    reach = max(1, int(round(0.15 * unit)))
    margin = max(2, int(round(0.4 * unit)))
    outside = max(3, int(round(1.2 * unit)))
    # A line may lean a little on a photo: each column also sees its neighbours.
    wide = ink.copy()
    for shift in range(1, reach + 1):
        wide[:, shift:] |= ink[:, :-shift]
        wide[:, :-shift] |= ink[:, shift:]
    full = []
    for x, top, bottom in zip(xs, tops, bottoms):
        x, top, bottom = int(x), int(round(top)), int(round(bottom))
        if not 0 <= x < width or top - outside < 0 or bottom + outside >= height or bottom - top < 3 * unit:
            continue
        column = wide[:, x]
        if column[top:bottom + 1].mean() < 0.95:
            continue
        if column[top - outside:top - margin].mean() > 0.6 or column[bottom + margin:bottom + outside].mean() > 0.6:
            continue  # runs on beyond the staff: a stem, or a line through to the next staff
        full.append(x)
    places, last = [], None
    for x in full:  # neighbouring columns are one line
        if last is None or x - last > 2 * reach + 2:
            places.append([x, x])
        else:
            places[-1][1] = x
        last = x
    # A barline is thin; a wider stroke is a note's beam, a thick block, or a double bar (kept, as one).
    return [(a + b) / 2 for a, b in places if b - a <= 1.5 * unit]


def aligned(upper: list[float], lower: list[float], unit: float, start: float | None = None,
            end: float | None = None) -> bool:
    """Do two staves have their barlines at the same places? Then they are sung at the same time.
    Two lines of music one after the other have measures of other widths. The lines at the very
    start and end of a system (within two staff spaces of `start` and `end`) do not count: every
    line of music on a page begins and ends at the same place."""
    if start is not None:
        upper = [x for x in upper if x > start + 2 * unit]
        lower = [x for x in lower if x > start + 2 * unit]
    if end is not None:
        upper = [x for x in upper if x < end - 2 * unit]
        lower = [x for x in lower if x < end - 2 * unit]
    if len(upper) < 2 or len(lower) < 2:
        return False
    tolerance = 1.0 * unit
    matched = sum(1 for x in upper if any(abs(x - y) <= tolerance for y in lower))
    return matched >= 2 and matched >= 0.7 * max(len(upper), len(lower))


def apart(upper: list[float], lower: list[float], unit: float, start: float | None = None,
          end: float | None = None) -> bool:
    """Do two staves clearly have their barlines at other places? Then they are two lines of music one
    after the other, whatever seems to join them at their left end: the fold of the book or the edge
    of the page runs down beside every staff like a system's line. Staves sung at the same time have
    their barlines in the same places, always. True only with enough barlines on both to tell."""
    if start is not None:
        upper = [x for x in upper if x > start + 2 * unit]
        lower = [x for x in lower if x > start + 2 * unit]
    if end is not None:
        upper = [x for x in upper if x < end - 2 * unit]
        lower = [x for x in lower if x < end - 2 * unit]
    if len(upper) < 3 or len(lower) < 3:
        return False
    matched = sum(1 for x in upper if any(abs(x - y) <= 1.0 * unit for y in lower))
    return matched == 0


# --- Names printed beside the staves -----------------------------------------------------------

_LABELS = [
    ("descant", r"descant|obbligato|데스칸트"),
    ("melody", r"melody|melodie|melodía|멜로디|주선율"),
    ("harmony", r"harmony|harmonie|화음"),
    ("upper", r"soprano|sopran|alto|alt|women|treble|소프라노|알토|여성"),
    ("lower", r"tenor|bass|baritone|men|테너|베이스|남성"),
    ("refrain", r"refrain|chorus|후렴"),
    ("verses", r"verses?|stanzas?|unison|절"),
]
# The name, then nothing, or what follows a name ("(Verse 2 only)", ": Unison"); never a hyphen ("alt - ed").
_LABEL = [(kind, re.compile(rf"^[\W\d_]*(?:{words})(?:\s*$|\s*[(:,.]|\s+(?!-)\S)", re.I)) for kind, words in _LABELS]


def label_kind(text: str) -> str | None:
    """What a short printed name says about the staff it stands at; None for any other text.
    Only the start of the text is looked at ("Descant (Verse 2 only)" is a descant), and only
    short text: a line of words to sing that happens to begin with "All" is no name."""
    text = text.strip()
    if not text or len(text) > 40:
        return None
    for kind, pattern in _LABEL:
        if pattern.match(text):
            return kind
    return None


def labels_of(staves: list[dict], items: list[dict]) -> list[list[str]]:
    """For every staff (boxes in the photo's coordinates: x0, x1, top, bottom; top to bottom),
    the kinds of the names printed at its left end. A name stands just above the staff, at its
    left end (or left of it), or just below it ("Alto" under the women's staff); it belongs to
    the nearest staff, and a name above counts as nearer than one below."""
    found: list[list[str]] = [[] for _ in staves]
    for index, kind, _ in _names_at(staves, items):
        found[index].append(kind)
    return found


_TENOR = re.compile(r"tenor|테너", re.I)
_BASS = re.compile(r"bass|baritone|베이스", re.I)
_MEN = re.compile(r"\bmen\b|남성", re.I)


def lone_men(staves: list[dict], items: list[dict]) -> str | None:
    """"tenor" when the only name printed at the men's staves is the tenor's, "bass" when it is
    the bass's alone; None when both are named ("Tenor/Bass", "Men"), or neither. A page that
    prints "Tenor" at its bass staff and no bass has three voices: the one line of that staff is
    not sung by two."""
    names = [text for _, kind, text in _names_at(staves, items) if kind == "lower"]
    if any(_MEN.search(name) for name in names):
        return None
    tenor, bass = any(_TENOR.search(name) for name in names), any(_BASS.search(name) for name in names)
    return "tenor" if tenor and not bass else "bass" if bass and not tenor else None


def _names_at(staves: list[dict], items: list[dict]) -> list[tuple[int, str, str]]:
    """(staff, kind, text) of every printed name that stands at a staff: see labels_of."""
    found: list[tuple[int, str, str]] = []
    for item in items:
        kind = label_kind(item.get("text", ""))
        if kind is None:
            continue
        cy = (item["top"] + item["bottom"]) / 2
        best, best_distance = None, None
        for index, box in enumerate(staves):
            height = max(box["bottom"] - box["top"], 1.0)
            width = max(box["x1"] - box["x0"], 1.0)
            if not (box["x0"] - 1.5 * height <= item["left"] <= box["x0"] + 0.3 * width):
                continue
            if cy <= box["top"] + 0.3 * height:
                distance = box["top"] - cy
            elif cy >= box["bottom"] - 0.3 * height:
                distance = 1.5 * (cy - box["bottom"])
            else:
                distance = 0.0  # beside the staff, left of its lines
            if distance > 3 * height:
                continue
            if best_distance is None or distance < best_distance:
                best, best_distance = index, distance
        if best is not None:
            found.append((best, kind, item.get("text", "").strip()))
    return found


# --- Which staves are one system, and which of them are sung -------------------------------------


def _aligned_link(staves: list[dict], index: int) -> bool:
    """Do the barlines of a staff and the next one, standing at the same places, make them one
    system although nothing joins them at the left end? Only where one of the two stands alone
    (not joined to another staff on its other side): two joined pairs whose bars happen to line up
    are two systems of a choir page, not one of four staves. And only where they stand no further
    apart than staves that are joined (or, with none joined, than the nearest two staves of the page),
    `gap` being the space between a staff and the next one, in heights of a staff."""
    staff = staves[index]
    if not staff.get("aligned") or index + 1 >= len(staves):
        return False
    above_alone = index == 0 or not staves[index - 1].get("joined")
    below_alone = not staves[index + 1].get("joined")
    if not (above_alone or below_alone):
        return False
    gap = staff.get("gap")
    if gap is None:
        return True
    joined = [other["gap"] for other in staves[:-1] if other.get("joined") and other.get("gap") is not None]
    every = [other["gap"] for other in staves[:-1] if other.get("gap") is not None]
    usual = median(joined) if joined else min(every)
    return gap <= 1.5 * usual + 0.25


def plan(staves: list[dict]) -> dict:
    """Systems and sung staves of a page. `staves`, top to bottom, each with
      joined: True when it is joined to the next staff at the left end (system line, brace,
              bracket) or by barlines running through to it;
      aligned: True when its barlines stand where those of the next staff stand;
      gap: (may be left out) the space to the next staff, in heights of a staff;
      labels: the kinds of the names printed at it (see labels_of).
    Answers {"systems": [{"staves": [...], "sung": [...], "roles": {index: role}}], "slots": n,
    "voices": "choir" | "parts" | "melody", "descant": dropped any, "uniform": every system alike}.
    role is one of "melody", "harmony", "upper", "lower" or None (not known)."""
    systems: list[list[int]] = []
    linked = [_aligned_link(staves, index) for index in range(len(staves))]
    for index, staff in enumerate(staves):
        if systems and (staves[index - 1].get("joined") or linked[index - 1]):
            systems[-1].append(index)
        else:
            systems.append([index])

    result = []
    descant = False
    named_before: dict[int, list[str | None]] = {}  # staves in a system -> roles of the last system named so
    for members in systems:
        roles: list[str | None] = []
        for index in members:
            kinds = staves[index].get("labels") or []
            role = next((kind for kind in ("descant", "melody", "harmony", "upper", "lower") if kind in kinds), None)
            roles.append(role)
        if any(roles):
            named_before[len(members)] = roles
        elif len(members) in named_before and len(members) > 1:
            roles = list(named_before[len(members)])  # the following systems of a section are named once
        # A lone staff above the choir's bracket: the top staff is not joined at its left end to the
        # bracketed staves below, which are joined to each other.
        if len(members) >= 3 and roles[0] is None and not staves[members[0]].get("joined") \
                and all(staves[index].get("joined") for index in members[1:-1]):
            roles[0] = "descant"
        sung = [index for index, role in zip(members, roles) if role != "descant"]
        if len(sung) < len(members):
            descant = True
        if not sung:  # only a descant was found: better a descant than nothing
            sung = list(members)
        result.append({"staves": members, "sung": sung,
                       "roles": {index: role for index, role in zip(members, roles) if index in sung and role}})

    slots = max(len(system["sung"]) for system in result) if result else 0
    every_role = {role for system in result for role in system["roles"].values()}
    if slots >= 2 and ("melody" in every_role or "harmony" in every_role) and not every_role & {"upper", "lower"}:
        voices = "parts"
    elif slots == 2:
        voices = "choir"
    elif slots == 1:
        voices = "melody"
    else:
        voices = "parts"
    return {"systems": result, "slots": slots, "voices": voices, "descant": descant,
            "uniform": len({len(system["sung"]) for system in result}) <= 1 and not descant}


def slot_places(system: dict, slots: int, bass: list[bool]) -> list[int]:
    """Which voice slot each sung staff of a system fills (`bass`: does that staff read in the bass
    clef). A full system fills them in order. A system with fewer staves: the melody (or a lone
    treble staff) is the top slot, a harmony the second, a bass staff the bottom one."""
    sung = system["sung"]
    if len(sung) >= slots:
        return list(range(slots))[:len(sung)]
    roles = system.get("roles") or {}
    places: list[int] = []
    free = list(range(slots))
    lows = [i for i, index in enumerate(sung) if bass[i] or roles.get(index) == "lower"]
    for i, index in enumerate(sung):
        role = roles.get(index)
        if role == "harmony" and 1 in free:
            place = 1
        elif i in lows:
            place = free[-(len(lows) - lows.index(i))] if len(free) >= len(lows) - lows.index(i) else free[-1]
        else:
            place = free[0]
        places.append(place)
        free.remove(place)
    return places


# --- Song headings, for POST /layout -------------------------------------------------------------

_NUMBER = re.compile(r"^\s*(\d{1,4})[A-Da-d]?\s*$")
_RUNNING = re.compile(r"^\s*(\d{1,4})\s*[—–\-]+\s*(\S.*)$")
# What ends a running head besides a clear "cont.": "cont." misread ("CONE.", "C0NT.") and the page's count "(2)".
_RUNNING_TAIL = re.compile(r"(?:[,\s]+c[o0][a-z0-9]{1,4}\.?)?\s*\(\d{1,2}\)\s*$|,\s*c[o0][a-z0-9]{1,4}\.\s*$", re.I)
# A number and a title read as one line of text: "231 MORNING SONG", "EVENING HYMN 232".
_JOINED_BEFORE = re.compile(r"^\s*(\d{1,4})\s+([^\d\s].*)$")
_JOINED_AFTER = re.compile(r"^(.*[^\d\s])\s+(\d{1,4})\s*$")
_CONTINUED = re.compile(r"[,.\s]*\(?\s*(?:cont(?:inued)?|계속)\b.*$", re.I)
_CREDIT = re.compile(r"©|\(c\)|copyright|reserved|text:|music:|words:|tune:|arr\.|publish|admin|used by|permission|"
                     r"작사|작곡|편곡|\bb\.\s*\d{4}", re.I)


def _odd_word(word: str) -> bool:
    if not any(ch.lower() != ch.upper() for ch in word):
        return False  # no letters with a case (Korean)
    return not (word.isupper() or word.islower() or (word[0].isupper() and word[1:].islower())
                or re.fullmatch(r"Ma?c[A-Z][a-z]+", word))


def _tidy_title(text: str | None) -> str | None:
    """A title with words of odd casing ("Holy Is His NaMe", "THE LORd Is NEAR": the reader mixes
    small capitals up) written plainly: all in capitals where most of its letters are, else every
    word with a capital and small letters. A title without such a word stays as it is."""
    if not text:
        return text
    words = re.findall(r"[^\W\d_]+", text)
    if not any(_odd_word(word) for word in words):
        return text
    letters = [ch for word in words for ch in word if ch.isalpha() and ch.lower() != ch.upper()]
    if sum(ch.isupper() for ch in letters) > 0.6 * len(letters):
        return text.upper()
    return re.sub(r"[^\W\d_]+", lambda match: match.group(0)[0].upper() + match.group(0)[1:].lower(), text)


def tidy_title(text: str | None) -> str | None:
    """A title read off a page as it is shown to a singer: odd casing put right (see _tidy_title)
    and "cont." / "(continued)" left off."""
    if not text:
        return text
    plain = _CONTINUED.sub("", text).strip(" ,.-—–") if _continued(text) else text
    return _tidy_title(plain or text)


def _continued(text: str) -> bool:
    """Does a heading say that the hymn goes on from an earlier page ("cont.", "(continued)", "계속")?"""
    return bool(_CONTINUED.search(text)) and bool(re.search(r"cont|계속", text, re.I))


def _height(item: dict) -> float:
    """The height of a line of text: of its box along the line, so a slanting line is not taller."""
    return item.get("height") or max(item["bottom"] - item["top"], 1.0)


def _capitals(text: str) -> bool:
    letters = [ch for ch in _CONTINUED.sub("", text) if ch.isalpha()]
    return len(letters) >= 4 and sum(ch.isupper() for ch in letters) >= 0.6 * len(letters)


def _overlap(a: dict, b: dict) -> float:
    shared = min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])
    return shared / max(min(a["bottom"] - a["top"], b["bottom"] - b["top"]), 1.0)


def headings(items: list[dict], width: int, height: int, bounds: tuple[float, float] | None = None) -> list[dict]:
    """The headings of the songs on a page, top to bottom: [{"y_top", "y_bottom", "number", "title"}],
    the y values as fractions of the photo's height. `items`: lines of text read off the photo
    (text, left, right, top, bottom, height, score); `bounds`: the columns of the page itself
    (text beyond them is the neighbouring page's).

    A heading is a hymn number (digits alone, printed clearly larger than the words to sing),
    with the title beside it, or a running head at the top of a page ("379 — HOLY IS HIS NAME,
    cont."). A title with no number counts only when it is large, centred on the page, and no
    numbered heading is there to say otherwise."""
    left, right = bounds if bounds else (0.0, float(width))
    page = [item for item in items if item.get("score", 1.0) >= 0.6 and item.get("text", "").strip()
            and left - 0.01 * width <= (item["left"] + item["right"]) / 2 <= right + 0.01 * width]
    if not page:
        return []
    usual = median(_height(item) for item in page)
    found: list[dict] = []
    for item in page:
        text = item["text"].strip()
        size = _height(item) / usual
        number = _NUMBER.match(text)
        running = _RUNNING.match(text)
        if number and (size >= 1.3 if len(number.group(1)) >= 2 else size >= 1.6):
            # The title is printed in the same row: large words beside the number.
            row = [other for other in page if other is not item and _overlap(item, other) >= 0.3
                   and _height(other) >= 1.12 * usual and not _NUMBER.match(other["text"].strip())
                   and label_kind(other["text"]) is None and not _CREDIT.search(other["text"])]
            title = " ".join(other["text"].strip() for other in sorted(row, key=lambda o: o["left"])) or None
            parts = [item, *row]
            found.append({"top": min(p["top"] for p in parts), "bottom": max(p["bottom"] for p in parts),
                          "number": number.group(1), "title": title, "continued": _continued(title or "")})
        elif (joined := _JOINED_BEFORE.match(text) or _JOINED_AFTER.match(text)) and size >= 1.3 \
                and not _CREDIT.search(text) and label_kind(text) is None:
            number_text, title = (joined.group(1), joined.group(2)) if joined.re is _JOINED_BEFORE else (joined.group(2), joined.group(1))
            if sum(ch.isalpha() for ch in title) >= 4 and " - " not in title:
                found.append({"top": item["top"], "bottom": item["bottom"], "number": number_text, "title": title.strip(),
                              "continued": _continued(title)})
        elif running and _capitals(running.group(2)) and item["top"] < 0.25 * height and not _CREDIT.search(text):
            # "231 — ALLELUIA! HURRY, THE LORD IS NEAR, cont. (2)" at the top of a following page.
            title = _RUNNING_TAIL.sub("", _CONTINUED.sub("", running.group(2))).strip(" ,.-—–") or None
            # A running head is always the top of a following page of that hymn.
            found.append({"top": item["top"], "bottom": item["bottom"], "number": running.group(1), "title": title,
                          "continued": True})
    if not found:
        centre = (left + right) / 2
        for item in page:
            text = item["text"].strip()
            letters = sum(ch.isalpha() for ch in text)
            middle = (item["left"] + item["right"]) / 2
            if (_height(item) >= 1.4 * usual and letters >= 4 and abs(middle - centre) < 0.12 * (right - left)
                    and label_kind(text) is None and not _CREDIT.search(text) and " - " not in text):
                found.append({"top": item["top"], "bottom": item["bottom"], "number": None, "title": text,
                              "continued": _continued(text)})
    # One heading per row: a number and a title read as two lines of text are one heading.
    found.sort(key=lambda h: h["top"])
    merged: list[dict] = []
    for heading in found:
        if merged and _overlap(merged[-1], heading) >= 0.3:
            last = merged[-1]
            last["top"], last["bottom"] = min(last["top"], heading["top"]), max(last["bottom"], heading["bottom"])
            last["number"] = last["number"] or heading["number"]
            last["title"] = last["title"] or heading["title"]
            last["continued"] = last["continued"] or heading["continued"]
            continue
        merged.append(dict(heading))
    return [{"y_top": round(max(0.0, h["top"]) / height, 4), "y_bottom": round(min(float(height), h["bottom"]) / height, 4),
             "number": h["number"], "title": _tidy_title(h["title"] and _CONTINUED.sub("", h["title"]).strip(" ,.-—–") or h["title"]),
             "continued": bool(h["continued"])} for h in merged]


# --- What on a hymnal page is not words to sing ---------------------------------------------------

# A printed name alone, or with what follows a name ("Descant (Verse 2 only)", "Verses: Unison").
# Stricter than _LABEL: a line of words to sing may begin with "Men of ...", never with "Men:".
_NAME_ONLY = [re.compile(rf"^[\W\d_]*(?:{words})\s*(?:$|[(:].*$)", re.I) for _, words in _LABELS]
# Endings, D.C. and the like, and the line to go on with: "Fine", "D.C. al Fine", "(Final time)",
# "to Verses", "1-4", "1, 2", "1.3." (the verses an ending is for).
_MARK = re.compile(r"^\W*(?:\d+(?:\s*[-–,&.]\s*\d+)+\.?|fine|d\.\s*[cs]\.?(?:\s*al\s+(?:fine|coda))?|da\s+capo.*|dal\s+segno.*|"
                   r"coda|to\s+coda|final(?:\s+time)?|last\s+time|(?:go\s+)?to\s+(?:the\s+)?(?:verses?|refrain|chorus|coda)|"
                   r"(?:verses?|refrain|chorus)\s+\d+(?:\s*[-–,&]\s*\d+)*(?:\s+only)?|repeat\b.*)\W*$", re.I)
# Who wrote it: "Text: Magnificat ...", "Music: ...", "© 1985 ...", "John Smith (1820-1890)".
_CREDIT_LINE = re.compile(r"©|\(c\)|copyright|all rights|^\W*(?:text|music|words|tune|harm(?:ony)?|arr(?:anged)?|descant)\b"
                          r"[^:]{0,20}:|^\W*(?:arr|harm)\.|작사|작곡|편곡|\b1[5-9]\d\d\s*[-–]\s*(?:1[5-9]|20)?\d\d\b", re.I)


def _not_sung_text(text: str) -> bool:
    plain = text.strip()
    if not plain:
        return True
    if plain.startswith("*"):
        return True  # "*Refrain", "*Repeat Final Refrain.": a direction with its footnote mark
    if len(plain) <= 40 and any(pattern.match(plain) for pattern in _NAME_ONLY):
        return True
    return bool(_MARK.match(plain)) or bool(_CREDIT_LINE.search(plain))


def _edge_at(box: dict, side: str, x: float) -> float:
    """The height of a staff's top or bottom line at x (the staff may lie slanted)."""
    a, b = box[f"{side}0"], box[f"{side}1"]
    width = box["x1"] - box["x0"]
    if width <= 0:
        return (a + b) / 2
    return a + (b - a) * (x - box["x0"]) / width


def words_to_sing(items: list[dict], report: dict | None) -> list[dict]:
    """The read lines of a hymnal page reader.py grouped itself (see its report) without what is
    no word to sing: the names beside the staves ("Descant", "Tenor", "Harmony"), endings and
    marks ("Fine", "(Final time)", "to Verses"), who wrote it ("Text: ..."), headings in large
    capitals, text wholly beside the staves (the neighbouring page), the words of a staff
    that is not sung (a descant's words under it would be taken for one more verse), and what
    stands deeper under the last staff than words under any staff of the page do."""
    if not report or report.get("kind") != "hymn":
        return items
    systems = report.get("systems") or []
    sung = [box for system in systems for box in system.get("sung") or []]
    dropped = [box for system in systems for box in system.get("dropped") or []]
    if not sung:
        return [item for item in items if not _not_sung_text(item.get("text", ""))]

    def top(box: dict) -> float:
        return min(box["top0"], box["top1"])

    def bottom(box: dict) -> float:
        return max(box["bottom0"], box["bottom1"])

    every = sorted(sung + dropped, key=top)
    height = median([bottom(box) - top(box) for box in every]) or 1.0
    bands = []  # (from, to) heights where the words belong to a staff nobody sings
    for box in dropped:
        below = [top(other) for other in every if top(other) > bottom(box) and other not in dropped]
        bands.append((top(box) - 0.5 * height, min(below) if below else bottom(box) + 4 * height))
    # How deep words go under a system: down to the next system; under the last one no deeper.
    lasts = [max((bottom(box) for box in system.get("sung") or []), default=None) for system in systems]
    firsts = [min((top(box) for box in system.get("sung") or []), default=None) for system in systems]
    gaps = [b - a for a, b in zip(lasts, firsts[1:]) if a is not None and b is not None and b > a]
    deepest = max(lasts[-1] if lasts[-1] is not None else bottom(sung[-1]), max(bottom(box) for box in sung))
    reach = max(gaps) if gaps else 6 * height
    # Words stand over the staves, not beside them: text wholly left or right of every staff is
    # the neighbouring page's (a verse number in the margin stays).
    left = min(box["x0"] for box in every) - 0.5 * height
    right = max(box["x1"] for box in every) + 0.5 * height
    usual = median([_height(item) for item in items]) if items else 0.0
    kept = []
    for item in items:
        y = item.get("y", (item["top"] + item["bottom"]) / 2)
        if _not_sung_text(item.get("text", "")):
            continue
        if usual and _capitals(item.get("text", "")) and _height(item) >= 1.25 * usual:
            # A heading in large capitals ("232 ADVENT LAMB OF GOD"): kept to find the title by, never sung.
            kept.append({**item, "title_only": True})
            continue
        cx = (item["left"] + item["right"]) / 2
        if any(box["x0"] <= cx <= box["x1"]
               and _edge_at(box, "top", cx) <= y <= _edge_at(box, "bottom", cx)
               for box in every):
            continue  # on a staff: a note head read as "e" or "P"; words are sung between staves
        if re.fullmatch(r"\s*\d\W?\s*", item.get("text", "")) and not re.fullmatch(r"\s*\d[.,:)]\s*", item["text"]) and any(
                box["x0"] - height <= cx <= box["x1"]
                and _edge_at(box, "top", cx) - 0.3 * height <= y <= _edge_at(box, "bottom", cx) + 0.3 * height
                for box in every):
            continue  # a lone figure at a staff (the "8" under a clef, a triplet): no verse of its own
        if (item["right"] < left or item["left"] > right) and not re.fullmatch(r"\s*\d{1,2}[.,:)]?\s*", item.get("text", "")):
            continue
        if any(start <= y < end for start, end in bands):
            continue
        if y > deepest + reach:
            continue
        kept.append(item)
    return kept
