"""Readings that look wrong, said in the answer so the app can show where to look (`doubts`, see
docs/api.md). Each finding is a stretch of measures and a reason:

    {"measure": 7, "to": 9, "reason": "extra_parts"}      ("to" only when the stretch is longer than one)

Only plain numbers and words go in: the song as it will be sent, and what reader.py noted about the
systems of the page. Every rule is meant to stay quiet on a good page: a false alarm costs the person's trust.

  unnamed_parts   three or more parts the reading could not name (P1, P2, ...) on a page that is no
                  choir page with piano: the staves were not put together into a choir's systems.
  extra_parts     a part that starts late, or stops early, while a part below it sings on: a system
                  read as parts of its own beside the others (a hymn's choir has every voice from
                  the first system on; a melody alone first, the choir after, is no such case).
  low_melody      the top part of a page of several parts sings nothing but low notes (middle C or
                  lower) for two measures or more: an inner voice taken into the melody.
  crowded_part    one part has far more notes in each measure than every other part.
  uneven_systems  a line of music with far fewer measures than the other lines like it (as wide,
                  as many staves) whose measures hold more notes than theirs: two measures read as
                  one. (A line of long measures with as many notes in each, a hymn's verse line, is music.)
  merged_measure  the staves of one line were read with different numbers of measures: a barline
                  missed on one of them.
  word_cut        a line of words ends on a syllable that wants more ("De-") while notes without
                  words follow: the last syllable was not read.
"""
from __future__ import annotations

import re
from statistics import median

LOW = 60            # middle C: a melody that stays at or below it is no melody
LOW_RUN = 2         # measures in a row
CROWDED = 1.6       # this many times the notes per measure of the next fullest part ...
CROWDED_MORE = 15   # ... and this many notes more
UNEVEN = 0.65       # a line with fewer than this share of the measures of the fullest line like it ...
UNEVEN_FEWER = 2    # ... and at least this many fewer
SAME_WIDTH = 0.15   # lines whose widths differ by less than this share are alike
FULLER = 1.25       # ... and its measures this many times as full of notes as those of the lines like it


def _stretch(first: int, last: int, reason: str) -> dict:
    found = {"measure": int(first), "reason": reason}
    if last > first:
        found["to"] = int(last)
    return found


def _measures_of(part: dict) -> list[int]:
    return sorted({note["measure"] for note in part.get("notes", [])})


def unnamed_parts(song: dict) -> list[dict]:
    parts = song.get("parts") or []
    if song.get("layout") == "choir" or len(parts) < 3:
        return []
    if not all(re.fullmatch(r"P\d+", part.get("id", "")) for part in parts):
        return []
    numbers = [measure["number"] for measure in song.get("measures", [])]
    return [_stretch(min(numbers), max(numbers), "unnamed_parts")] if numbers else []


def extra_parts(song: dict) -> list[dict]:
    if song.get("layout") == "choir":
        return []  # a choir piece rests a voice for whole pages
    parts = [part for part in song.get("parts") or [] if part.get("notes")]
    found = []
    spans = [(_measures_of(part)[0], _measures_of(part)[-1]) for part in parts]
    for index, (first, last) in enumerate(spans):
        below = spans[index + 1:]
        late = [other for other in below if other[0] < first - 1]
        early = [other for other in below if other[1] > last + 1]
        if late or early:
            found.append(_stretch(first, last, "extra_parts"))
    return found


def low_melody(song: dict) -> list[dict]:
    parts = song.get("parts") or []
    if len(parts) < 2:
        return []
    by_measure: dict[int, list[int]] = {}
    for note in parts[0].get("notes", []):
        by_measure.setdefault(note["measure"], []).append(note["midi"])
    low = sorted(number for number, pitches in by_measure.items() if len(pitches) >= 2 and max(pitches) <= LOW)
    found, run = [], []
    for number in low + [None]:
        if run and (number is None or number != run[-1] + 1):
            if len(run) >= LOW_RUN:
                found.append(_stretch(run[0], run[-1], "low_melody"))
            run = []
        if number is not None:
            run.append(number)
    return found


def crowded_part(song: dict) -> list[dict]:
    parts = [part for part in song.get("parts") or [] if part.get("notes")]
    if len(parts) < 3:
        return []
    # Notes per measure sung: a voice that rests for a while (a melody alone first) is no fuller.
    density = [len(part["notes"]) / len(_measures_of(part)) for part in parts]
    found = []
    for index, part in enumerate(parts):
        others = max(density[:index] + density[index + 1:])
        sung = len(_measures_of(part))
        if density[index] >= CROWDED * others and (density[index] - others) * sung >= CROWDED_MORE:
            measures = _measures_of(parts[index])
            found.append(_stretch(measures[0], measures[-1], "crowded_part"))
    return found


def systems_of(musicxml: str | None) -> list[int]:
    """How many measures each line of music has, from the line breaks the engine wrote (the first part)."""
    if not musicxml:
        return []
    part = re.search(r"<part\b.*?</part>", musicxml, re.S)
    if not part:
        return []
    counts: list[int] = []
    for measure in re.findall(r"<measure\b.*?</measure>", part.group(0), re.S):
        if not counts or 'new-system="yes"' in measure:
            counts.append(0)
        counts[-1] += 1
    return counts


def uneven_systems(song: dict, report: dict | None) -> list[dict]:
    counts = systems_of(song.get("musicxml"))
    measures = song.get("measures") or []
    if len(counts) < 2 or sum(counts) != len(measures):
        return []
    lines = (report or {}).get("systems") or []
    shapes, start = [], 0
    for index, count in enumerate(counts):
        line = lines[index] if len(lines) == len(counts) else {}
        boxes = line.get("sung") or []
        width = max((box["x1"] - box["x0"] for box in boxes), default=None)
        staves = len(boxes)
        if not staves:
            # Not noted (a page the engine grouped itself): the parts that sing in the line tell
            # how many staves it has (a melody alone, or the melody and a harmony).
            numbers = {measure["number"] for measure in measures[start:start + count]}
            staves = sum(1 for part in song.get("parts") or [] if any(note["measure"] in numbers for note in part.get("notes", [])))
        numbers = {measure["number"] for measure in measures[start:start + count]}
        sounded = sum(1 for part in song.get("parts") or [] for note in part.get("notes", []) if note["measure"] in numbers)
        shapes.append({"count": count, "staves": staves, "width": width, "full": sounded / count})
        start += count
    found, start = [], 0
    for index, shape in enumerate(shapes):
        alike = [other for other in shapes
                 if other["staves"] == shape["staves"]
                 and (shape["width"] is None or other["width"] is None
                      or abs(other["width"] - shape["width"]) <= SAME_WIDTH * max(other["width"], shape["width"]))]
        fullest = max(other["count"] for other in alike)
        others = [other["full"] for other in alike if other is not shape]
        fuller = bool(others) and shape["full"] >= FULLER * median(others)
        if shape["count"] < UNEVEN * fullest and fullest - shape["count"] >= UNEVEN_FEWER and fuller:
            first = measures[start]["number"]
            found.append(_stretch(first, first + shape["count"] - 1, "uneven_systems"))
        start += shape["count"]
    return found


def merged_measure(song: dict, report: dict | None) -> list[dict]:
    """reader.py notes for a page it put together itself how many measures each staff of a line was
    read with ("counts"); staves of one line must agree."""
    lines = (report or {}).get("systems") or []
    measures = song.get("measures") or []
    if not lines or sum(line.get("measures", 0) for line in lines) != len(measures):
        return []
    found, start = [], 0
    for line in lines:
        counts = [count for count in line.get("counts") or [] if count]
        if len(set(counts)) > 1:
            first = measures[start]["number"]
            found.append(_stretch(first, first + line["measures"] - 1, "merged_measure"))
        start += line.get("measures", 0)
    return found


def word_cut(song: dict) -> list[dict]:
    found = []
    for part in song.get("parts") or []:
        notes = sorted(part.get("notes", []), key=lambda note: note["onset"])
        verses = {verse for note in notes for verse in (note.get("lyrics") or {})}
        for verse in sorted(verses):
            sung = [index for index, note in enumerate(notes) if (note.get("lyrics") or {}).get(verse)]
            last = sung[-1]
            text = notes[last]["lyrics"][verse].strip()
            after = notes[last + 1:]
            if text.endswith("-") and after and len({note["measure"] for note in after}) >= 1 \
                    and notes[-1]["measure"] > notes[last]["measure"]:
                found.append(_stretch(notes[last]["measure"], notes[-1]["measure"], "word_cut"))
        break  # the words go with the top part
    return found


def look(song: dict, report: dict | None = None) -> list[dict]:
    """Every finding for one page, earliest first, each reason once per stretch."""
    found: list[dict] = []
    # A piano piece has no voices to name and nobody sings: the rules about parts and words are a
    # choir's (a hand that plays one line and then two is no "part that starts late").
    rules = () if song.get("layout") == "piano" else (unnamed_parts, extra_parts, low_melody, crowded_part, word_cut)
    for rule in rules:
        found += rule(song)
    found += uneven_systems(song, report)
    found += merged_measure(song, report)
    unique = {(item["measure"], item.get("to"), item["reason"]): item for item in found}
    return sorted(unique.values(), key=lambda item: (item["measure"], item["reason"]))
