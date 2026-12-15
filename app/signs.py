"""The signs that say in what order a song is sung: repeat signs, endings ("1", "2", "1-4", "Final"),
"to Verses", "D.C.", "Fine", and where the refrain and the verses begin.

Only what the page shows is reported, measure by measure; in what order the measures are then
played is worked out by the app, which has all the pages of a song (docs/api.md, "signs").
Repeat signs come from the engine's file, the words from the lines that were read: a word counts
when it stands just above a staff, and belongs to the measure under it.
"""
import re

_PART = re.compile(r"<part\s[^>]*>(.*?)</part>", re.S)
_MEASURE = re.compile(r'<measure\b[^>]*\bnumber="(\d+)"[^>]*>(.*?)</measure>', re.S)
_PIECE = re.compile(r"<barline\b[^>]*>(.*?)</barline>|<note>(.*?)</note>", re.S)
_POSITION = re.compile(r"<!--\s*imgpos:\s*(-?\d+),\s*(-?\d+)\s*-->")

_FIGURES = re.compile(r"^\W*(\d(?:\s*[-–,&.]\s*\d)*)\s*\.?(?:\s+|$)(.*)$", re.S)
_FINAL = re.compile(r"^\W*(?:final|last)(?:\s+time)?\b\W*$", re.I)
_TO = re.compile(r"\b(?:go\s+)?to\s+(?:the\s+)?(verses?|refrain|chorus|coda)\b", re.I)
_FINE = re.compile(r"^\W*fine?[l/]?\W*$", re.I)
_BACK = re.compile(r"^\W*(?:d\.?\s*([cs])\.?|da\s+(c)apo|dal\s+(s)egno)(?![a-z])(?:\W*al\W*(fine|coda|segno)?)?\W*$", re.I)
_REFRAIN = re.compile(r"^\W*(?:refrain|chorus|antiphon|response|estribillo)\b", re.I)
_VERSES = re.compile(r"^\W*(?:verses?|estrofas?)\b\W*(\d(?:\s*[-–,&]\s*\d)*)?", re.I)

ABOVE = 2.5  # a sign stands no higher above its staff than this many times the staff's height


def _times(figures: str) -> list[int]:
    """"1-4" → [1, 2, 3, 4]; "1, 2" and "1.3." → the figures named."""
    found = [int(figure) for figure in re.findall(r"\d", figures)]
    if re.fullmatch(r"\d\s*[-–]\s*\d", figures.strip()) and found[0] < found[1]:
        return list(range(found[0], found[1] + 1))
    return found


def read_text(text: str) -> list[dict]:
    """What a line that was read says about the order: a list of signs without their measure.
    "2" → an ending for the second time; "1-4 to Verses" → an ending and where to go on;
    "Final" → the last ending; "D.C. al Fine"; "Fine"; "Refrain"; "Verses"; "Verses 1, 2" → the verses of that stretch."""
    plain = " ".join(text.split())
    if not plain or len(plain) > 40:
        return []
    found = []
    figures = _FIGURES.match(plain)
    rest = plain
    if figures and (not figures.group(2) or _TO.search(figures.group(2)) or _FINAL.match(figures.group(2))):
        found.append({"kind": "ending", "times": _times(figures.group(1))})
        rest = figures.group(2)
    if _FINAL.match(rest):
        found.append({"kind": "ending", "final": True})
    elif (to := _TO.search(rest)) and len(rest) <= 30:
        where = to.group(1).lower()
        found.append({"kind": "to", "to": "verses" if where.startswith("verse") else "coda" if where == "coda" else "refrain"})
    elif _FINE.match(rest):
        found.append({"kind": "fine"})
    elif back := _BACK.match(rest):
        letter = next(group for group in back.groups()[:3] if group).lower()
        found.append({"kind": "dc" if letter == "c" else "ds", **({"al": back.group(4).lower()} if back.group(4) else {})})
    elif _REFRAIN.match(rest):
        found.append({"kind": "refrain"})
    elif verses := _VERSES.match(rest):
        # "Verse 2"; "Verses 1, 2" and "Verses 3-5": one stretch of music for several verses.
        sung = _times(verses.group(1)) if verses.group(1) else []
        found.append({"kind": "verses", **({"verse": sung[0]} if sung else {}), **({"verses": sung} if len(sung) > 1 else {})})
    return found


def _places(musicxml: str) -> tuple[list[dict], list[dict]]:
    """Every note and rest of the file with its place in the photo (measure, x, y), and the repeat
    signs and ending brackets the engine saw (measure, kind)."""
    places, seen = [], set()
    for part in _PART.findall(musicxml) or [musicxml]:
        for number, body in _MEASURE.findall(part):
            measure, sounded = int(number), False
            for piece in _PIECE.finditer(body):
                if piece.group(2) is not None:
                    sounded = True
                    where = _POSITION.search(piece.group(2))
                    if where:
                        places.append({"measure": measure, "x": int(where.group(1)), "y": int(where.group(2))})
                    continue
                bar = piece.group(1)
                if "forward" in bar:
                    seen.add((measure + 1 if sounded else measure, "repeat-start"))
                if "backward" in bar:
                    seen.add((measure if sounded else measure - 1, "repeat-end"))
                if re.search(r'<ending\b[^>]*type="start"', bar):
                    seen.add((measure + 1 if sounded else measure, "bracket"))
    return places, [{"measure": measure, "kind": kind} for measure, kind in sorted(seen) if measure >= 1]


def _line(box: dict, side: str, x: float) -> float:
    a, b = box[f"{side}0"], box[f"{side}1"]
    width = box["x1"] - box["x0"]
    return (a + b) / 2 if width <= 0 else a + (b - a) * (x - box["x0"]) / width


def _measures(boxes: list[dict], places: list[dict]) -> list[dict]:
    """The measures of one line of music (its staves), left to right: number, the first and the
    last thing in it. Every staff of the line counts: where the top one holds a single long note,
    another shows how far the measure reaches."""
    found: dict[int, list[float]] = {}
    for box in boxes:
        height = max(1.0, box["bottom0"] - box["top0"])
        for place in places:
            if box["x0"] - height <= place["x"] <= box["x1"] + height and \
                    _line(box, "top", place["x"]) - 1.2 * height <= place["y"] <= _line(box, "bottom", place["x"]) + 1.2 * height:
                found.setdefault(place["measure"], []).append(place["x"])
    return [{"number": number, "left": min(xs), "right": max(xs)} for number, xs in sorted(found.items(), key=lambda item: min(item[1]))]


def _measure_at(measures: list[dict], x: float) -> int:
    """The measure x lies in: a barline is taken to stand half-way between two measures' notes."""
    for measure, following in zip(measures, measures[1:]):
        if x < (measure["right"] + following["left"]) / 2:
            return measure["number"]
    return measures[-1]["number"]


def find_signs(musicxml: str, items: list[dict], staves: list[dict]) -> list[dict]:
    """The signs of a page, in order of measure. `staves`: for every line of music its staves, top
    one first (each x0, x1, top0, top1, bottom0, bottom1 in photo pixels; a single staff may be
    given bare); `items`: the lines that were read."""
    places, signs = _places(musicxml)
    backward = {sign["measure"] for sign in signs if sign["kind"] == "repeat-end"}
    brackets = {sign["measure"] for sign in signs if sign["kind"] == "bracket"}
    signs = [sign for sign in signs if sign["kind"] != "bracket"]
    for line in staves:
        line = [line] if isinstance(line, dict) else list(line)
        if not line:
            continue
        box = line[0]
        measures = _measures(line, places)
        if not measures:
            continue
        height = max(1.0, box["bottom0"] - box["top0"])
        here = []
        for item in items or []:
            if item.get("score", 1) < 0.6 or item["right"] < box["x0"] - height or item["left"] > box["x1"] + height:
                continue
            middle = (item["left"] + item["right"]) / 2
            y = item.get("y", (item["top"] + item["bottom"]) / 2)
            above = _line(box, "top", min(max(middle, box["x0"]), box["x1"])) - y
            if not 0 < above <= ABOVE * height:
                continue
            for sign in read_text(item["text"]):
                # Where a sign begins is in its measure: the figure of an ending stands in the corner of
                # its bracket, "D.C." and "Fine" end at the barline they belong to.
                here.append({"measure": _measure_at(measures, item["left"]), **sign})
        numbers = {measure["number"] for measure in measures}
        # A bare figure over a staff is an ending only beside something that says so: a repeat
        # sign or a bracket the engine saw in this line, "Final", "to Verses". Else it is a
        # fingering or the figure of a verse.
        told = bool(numbers & (backward | brackets)) or any(sign.get("final") or sign["kind"] == "to" for sign in here)
        here = [sign for sign in here if told or sign["kind"] != "ending" or sign.get("final")]
        # Nobody goes on to the verses from the last ending: "to Verses" printed at the far end of
        # the bracket before it was taken for its neighbour's (a measure with one long note is
        # judged narrower than it is).
        last = {sign["measure"] for sign in here if sign.get("final")}
        other = {sign["measure"] for sign in here if sign["kind"] == "ending" and not sign.get("final")}
        for sign in here:
            if sign["kind"] == "to" and sign["measure"] in last and sign["measure"] not in other:
                before = [m for m in other if m < sign["measure"]]
                if before:
                    sign["measure"] = max(before)
        # The first ending is often not read (a small "1" in the corner of its bracket): the
        # measure that closes with the repeat sign, right before the second ending, is it.
        endings = sorted((sign for sign in here if sign["kind"] == "ending"), key=lambda sign: sign["measure"])
        if endings and not any(1 in sign.get("times", []) for sign in endings):
            first = endings[0]["measure"]
            # (Or with "D.C." where the first ending leads back to the beginning.)
            back = backward | {sign["measure"] for sign in here if sign["kind"] == "dc"}
            if first - 1 in back and first - 1 in numbers and endings[0].get("times", [2])[0] != 1:
                begins = max((m for m in brackets if m < first and m in numbers), default=first - 1)
                here.append({"measure": begins, "kind": "ending", "times": [1], "guessed": True})
        signs += here
    # One of each kind in a measure, and an ending and its "to Verses" told together.
    merged: dict[tuple, dict] = {}
    for sign in signs:
        key = (sign["measure"], sign["kind"])
        merged[key] = {**merged.get(key, {}), **sign} if sign.get("guessed") is None else {**sign, **merged.get(key, {})}
    order = ["refrain", "verses", "repeat-start", "ending", "to", "repeat-end", "fine", "dc", "ds"]
    return sorted(merged.values(), key=lambda sign: (sign["measure"], order.index(sign["kind"])))


# Where a part of the song ends, and where one begins.
_ENDS_HERE = {"fine", "dc", "ds", "to", "repeat-end"}
_BEGINS_HERE = {"verses", "refrain", "repeat-start"}


def without_section_edges(problems: list[dict], signs: list[dict]) -> list[dict]:
    """The measures that hold too little, without those at the edge of a part of the song.

    A verse that begins with an upbeat stands after the refrain's last measure as a short measure
    of its own, and the measure before "D.C." or "Fine" is short by as much: printed so, like the
    first and the last measure of a page (which were never counted). A measure that holds too
    much stays a finding wherever it stands."""
    ends = {sign.get("measure") for sign in signs if sign.get("kind") in _ENDS_HERE
            or (sign.get("kind") == "ending" and sign.get("final"))}
    begins = {sign.get("measure") for sign in signs if sign.get("kind") in _BEGINS_HERE}
    begins |= {number + 1 for number in ends if isinstance(number, int)}
    edge = ends | begins
    return [problem for problem in problems
            if not (problem.get("measure") in edge and problem.get("actual", 0) < problem.get("expected", 0))]


def without_agreed_lengths(problems: list[dict], parts: list[dict]) -> list[dict]:
    """The measures that hold too little, without those every singer fills alike.

    A measure in another time (two beats among measures of four, the new time not read) is
    short for everyone by the same whole number of beats, each singer's notes running from its
    first beat to its end without a hole. A misreading loses a note of one staff, not the same
    beats of all of them. Asked for: three singers or more with notes there, all alike."""
    kept = []
    for problem in problems:
        actual, expected = problem.get("actual", 0), problem.get("expected", 0)
        if not (1 <= actual < expected and abs(actual - round(actual)) < 1e-6):
            kept.append(problem)
            continue
        singing = 0
        alike = True
        for part in parts:
            notes = sorted((n for n in part.get("notes", []) if n.get("measure") == problem.get("measure")),
                           key=lambda n: n.get("beat", 0))
            if not notes:
                continue
            singing += 1
            at = 1.0
            for note in notes:
                if abs(note.get("beat", 0) - at) > 0.02:
                    alike = False
                    break
                at += note.get("duration", 0)
            alike = alike and abs(at - 1.0 - actual) < 0.02
            if not alike:
                break
        if not (alike and singing >= 3):
            kept.append(problem)
    return kept
