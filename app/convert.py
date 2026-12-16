"""Turn the MusicXML written by the recognition engine into the JSON the phone app uses.

The app never talks to the server again after this, so the result has to carry
everything needed to play, draw and edit the score.
"""
from __future__ import annotations

import re
import warnings
import xml.etree.ElementTree as ET
from fractions import Fraction

import music21 as m21

from .layout import piano_solo

FORMAT_VERSION = 1
PART_IDS = ["S", "A", "T", "B"]
DEFAULT_TEMPO = 80


def _num(value) -> float:
    """Quarter-note lengths as plain numbers, exact for the common fractions."""
    return float(Fraction(value).limit_denominator(96))


def _staff_voices(staff: m21.stream.Part) -> list[list[dict]]:
    """Split one staff into an upper and a lower line of notes.

    Hymn-style scores put two singers on one staff. The engine reports them in a
    mixed way: sometimes as two voices, sometimes as one chord, often both within
    the same measure. So the split looks at every moment a note starts: with two
    or more different notes the top one is the upper singer's and the bottom one
    the lower singer's; a lone note belongs to its own voice, and to the other
    singer too when that singer has nothing else at that moment (unison).
    """
    upper: list[dict] = []
    lower: list[dict] = []
    two_lines = False

    for measure in staff.getElementsByClass(m21.stream.Measure):
        streams = (list(measure.voices) or [measure])[:2]
        starts: dict[float, list[dict]] = {}
        # Until when each line is busy with a note or a written rest, within this measure.
        busy = [0.0, 0.0]
        rests: list[tuple[float, float, int]] = []
        for index, stream in enumerate(streams):
            for element in stream.notesAndRests:
                offset = _num(element.offset)
                length = _num(element.quarterLength)
                if element.isRest:
                    rests.append((offset, offset + length, index))
                    continue
                # A tie belongs to one note: in a chord (two singers on one stem) each has its own.
                for sung in (list(element.notes) if element.isChord else [element]):
                    pitch = sung.pitch
                    starts.setdefault(offset, []).append({
                        "voice": index, "midi": pitch.midi, "name": pitch.nameWithOctave,
                        "duration": length, "tie": sung.tie.type if sung.tie else None,
                    })

        def add(target: list[dict], line: int, offset: float, event: dict, between: list[dict] | None = None) -> None:
            target.append({
                "measure": measure.number, "beat": offset + 1, "onset": _num(measure.offset) + offset,
                "duration": event["duration"], "midi": event["midi"], "name": event["name"], "tie": event["tie"],
            })
            if between:
                # What stands between the top and the bottom note of the staff: on a piano page the
                # hand plays it with them, and the app sounds and draws it there only ("layout":
                # "piano"). On a sung page it is as likely a misreading, and the app leaves it out.
                target[-1]["chord"] = [{"midi": e["midi"], "name": e["name"], "tie": e["tie"]} for e in between]
            busy[line] = max(busy[line], offset + event["duration"])

        def resting(line: int, offset: float) -> bool:
            voices = (line,) if len(streams) >= 2 else (0,)
            return any(start <= offset < end and voice in voices for start, end, voice in rests)

        for offset in sorted(starts):
            events = sorted(starts[offset], key=lambda e: e["midi"], reverse=True)
            if len({e["midi"] for e in events}) >= 2:
                two_lines = True
                between, taken = [], {events[0]["midi"], events[-1]["midi"]}
                for event in events[1:-1]:
                    if event["midi"] not in taken:
                        taken.add(event["midi"])
                        between.append(event)
                add(upper, 0, offset, events[0], between)
                add(lower, 1, offset, events[-1])
                continue
            # One pitch only: prefer the copy written in each line's own voice.
            own = {e["voice"]: e for e in reversed(events)}
            if 0 in own and 1 in own:
                two_lines = True
                add(upper, 0, offset, own[0])
                add(lower, 1, offset, own[1])
                continue
            line = 1 if 1 in own else 0
            event = events[0]
            add(upper if line == 0 else lower, line, offset, event)
            other = 1 - line
            if busy[other] <= offset and not resting(other, offset):
                add(lower if line == 0 else upper, other, offset, event)

    return [upper, lower] if two_lines else [upper]


def _measure_table(staff: m21.stream.Part, beats_per_measure: float) -> tuple[list[dict], list[dict]]:
    measures = []
    all_measures = list(staff.getElementsByClass(m21.stream.Measure))
    for measure in all_measures:
        streams = list(measure.voices) or [measure]
        filled = max((_num(s.highestTime) for s in streams), default=0.0)
        measures.append({"number": measure.number, "start": _num(measure.offset), "length": filled})
    return measures, _problems(measures, beats_per_measure)


def _problems(measures: list[dict], beats_per_measure: float) -> list[dict]:
    """The measures that hold too much or too little."""
    problems = []
    # Songs with a pickup end each line with a short measure and start the next with
    # the rest of it. Two short neighbours that add up to a full measure are that.
    split: set[int] = set()
    for position in range(1, len(measures) - 1):
        if position in split:
            continue
        pair = measures[position]["length"] + measures[position + 1]["length"]
        if measures[position]["length"] < beats_per_measure and round(pair - beats_per_measure, 3) == 0:
            split.update((position, position + 1))
    for position, entry in enumerate(measures):
        filled = entry["length"]
        is_edge = position == 0 or position == len(measures) - 1
        diff = round(filled - beats_per_measure, 3)
        # The first and last measure may be short on purpose (pickup measure).
        if diff > 0 or (diff < 0 and not is_edge and position not in split):
            problems.append({"measure": entry["number"], "expected": beats_per_measure, "actual": filled})
    return problems


# "<part " with its blank, so that the list of parts at the top ("<part-list>") is not taken for one.
_PART = re.compile(r"<part\s[^>]*>(.*?)</part>", re.S)
_MEASURE = re.compile(r'<measure\b[^>]*\bnumber="(\d+)"[^>]*>(.*?)</measure>', re.S)
_ATTRIBUTES = re.compile(r"<attributes>(.*?)</attributes>", re.S)


def time_is_printed(musicxml: str) -> bool:
    """Is a time signature printed on the page?

    The engine always writes one: when it saw none it makes one up from the lengths of
    the measures, and puts it in the very first block of the part, next to its own
    counting unit ("divisions"). One it really read stands in a block of its own,
    after the clef and the key. That difference is what is looked at here.
    """
    return any("<time>" in block and "<divisions>" not in block for block in _ATTRIBUTES.findall(musicxml))


_PLACE = re.compile(r"<!--\s*imgpos:\s*(-?\d+(?:\.\d+)?)\s*,")
_KEY = re.compile(r"<key\b[^>]*>\s*<fifths>\s*(-?\d+)\s*</fifths>")


class Numbered(int):
    """A measure number that also knows where its measure begins in the picture: `x`, the place
    of its leftmost note or rest as the engine noted it (None when it noted none)."""
    x: float | None = None


def staff_measures(musicxml: str) -> list[list[list[int]]]:
    """For every part of the file, for every line of music on the page: its measure numbers.
    Each number also carries where its measure begins in the picture (see Numbered)."""
    result = []
    for body in _PART.findall(musicxml):
        lines: list[list[int]] = [[]]
        for number, inside in _MEASURE.findall(body):
            if "new-system" in inside and lines[-1]:
                lines.append([])
            entry = Numbered(number)
            places = [float(place) for place in _PLACE.findall(inside)]
            entry.x = min(places) if places else None
            lines[-1].append(entry)
        result.append(lines)
    return result


def key_changes(musicxml: str) -> list[dict[int, int]]:
    """For every part of the file: {measure number: the key signature written in that measure}."""
    result = []
    for body in _PART.findall(musicxml):
        found = {}
        for number, inside in _MEASURE.findall(body):
            keys = _KEY.findall(inside)
            if keys:
                found[int(number)] = int(keys[-1])
        result.append(found)
    return result


_NOTE = re.compile(r"<note\b[^>]*>(.*?)</note>", re.S)


def curved_rests(musicxml: str) -> list[set[int]]:
    """For every part of the file: the measures in which a rest carries a tie or a slur.
    No rest has one in print: a note was read as a rest there."""
    result = []
    for body in _PART.findall(musicxml):
        found = set()
        for number, inside in _MEASURE.findall(body):
            if any("<rest" in note and ("<slur" in note or "<tied" in note) for note in _NOTE.findall(inside)):
                found.add(int(number))
        result.append(found)
    return result


def _keys_inside(changes: list[dict[int, int]], maps: list[dict[int, int]] | None, first: int,
                 lines: list[list[list[int]]] | None = None) -> dict[int, int]:
    """Where the key signature changes inside the page: {measure of the page: sharps}.

    A new key signature is printed on every staff at once. The engine reads each staff on its
    own and now and then misreads the signature at the start of one line, so a change counts
    only when every staff shows the same new signature in the same measure. A file with one
    part (a hymn on two staves, a single melody, one singer over a piano) has no second staff
    to say so: there a signature that differs at the start of a line is not believed at all,
    and only a change in the middle of a line counts (`lines`: staff_measures of the file).
    The page is then drawn in one key, as it was before changes were looked for; the pitches
    are right either way. Measure 1 is not in the answer: the key the page starts in is the
    page's own "key". `maps` gives, per staff, {number in the file: measure of the page}
    (None: the numbers are the same).
    """
    per_staff = []
    for index, found in enumerate(changes):
        numbers = maps[index] if maps else None
        per_staff.append({(numbers.get(number) if numbers else number): sharps for number, sharps in found.items()})
    alone: set[int | None] = set()
    if len(per_staff) == 1:
        numbers = maps[0] if maps else None
        starts = [int(line[0]) for line in (lines[0] if lines else []) if line]
        alone = {(numbers.get(number) if numbers else number) for number in starts}
    result, now = {}, first
    for measure in sorted(number for number in (per_staff[0] if per_staff else {}) if number):
        sharps = per_staff[0][measure]
        if measure == 1 or measure in alone or any(other.get(measure) != sharps for other in per_staff[1:]):
            continue
        if sharps != now:
            result[measure] = sharps
            now = sharps
    return result


def line_places(xs: list[list[float | None]]) -> list[list[int]] | None:
    """One line of music that the staves were read in with different numbers of measures:
    which measure of the line each staff's measures are, told from where they stand.

    `xs` has, per staff, where each of its measures begins in the picture. The staves with the
    most measures say where the measures of the line begin (the leftmost of them, measure by
    measure). A measure of a staff with fewer is the one it stands in: at or after that
    measure's beginning and before the next one's (a quarter of a measure of slack, since a
    first note with an accidental, or a rest in the middle of its measure, stands a little
    off). So after a barline that a staff missed its later measures are where they belong,
    not one early. None when the places are not known or make no sense (then the measures
    are counted from the left, as before).
    """
    most = max((len(staff) for staff in xs), default=0)
    full = [staff for staff in xs if len(staff) == most]
    if not most or any(x is None for staff in xs for x in staff):
        return None
    begins = [min(staff[place] for staff in full) for place in range(most)]
    if any(later <= earlier for earlier, later in zip(begins, begins[1:])):
        return None
    result = []
    for staff in xs:
        if len(staff) == most:
            result.append(list(range(most)))
            continue
        places = []
        for x in staff:
            place = 0
            for index in range(1, most):
                if x >= begins[index] - 0.25 * (begins[index] - begins[index - 1]):
                    place = index
            places.append(place)
        if any(later <= earlier for earlier, later in zip(places, places[1:])):
            return None
        result.append(places)
    return result


def shared_numbers(staves: list[list[list[int]]]) -> tuple[list[dict[int, int]], list[int], list[int]] | None:
    """Give the measures of several sung staves one common numbering, line by line.

    Each staff is read on its own, so one of them may come out with a measure more or
    less than the others (a barline missed). Counting on from there would push all its
    later measures out of step. So every line of music starts at the same number for
    all staves, and has as many measures as the staff with the most.

    Where the engine noted the places of the notes (staff_measures hands them on), a
    staff with fewer measures in a line has them where they stand in the picture (see
    line_places): the measure it lost is then a gap at its own place, and what follows
    is not pushed one measure early. Without places they are counted from the left.

    Returns, per staff, {number in the file: number in the song}; the first number of
    every line; and the numbers where the staves disagree (every measure that a staff
    has nothing for; counted from the left: the first measure that not all of them
    have). None when the staves do not even have the same lines.
    """
    if not staves or len({len(lines) for lines in staves}) != 1:
        return None
    maps: list[dict[int, int]] = [{} for _ in staves]
    starts, odd = [], []
    following = 1
    for line in range(len(staves[0])):
        counts = [len(lines[line]) for lines in staves]
        starts.append(following)
        places = None
        if min(counts) != max(counts):
            places = line_places([[getattr(number, "x", None) for number in lines[line]] for lines in staves])
        for index, lines in enumerate(staves):
            own = places[index] if places else range(len(lines[line]))
            for place, number in zip(own, lines[line]):
                maps[index][number] = following + place
        if places:
            odd.extend(sorted({following + place for own in places for place in range(max(counts)) if place not in own}))
        elif min(counts) != max(counts):
            odd.append(following + min(counts))
        following += max(counts)
    return maps, starts, odd


def _pitch_of(note: ET.Element) -> str | None:
    pitch = note.find("pitch")
    if pitch is None:
        return None
    return "|".join(pitch.findtext(part, "") for part in ("step", "alter", "octave"))


def _has(note: ET.Element, kind: str, way: str) -> bool:
    """Does the note carry a <tie> (kind "tie") or a curve not yet explained (kind "slur") of this way?"""
    if kind == "tie":
        return any(tie.get("type") == way for tie in note.findall("tie"))
    return any(slur.get("type") == way for notations in note.findall("notations") for slur in notations.findall("slur"))


def _tie(note: ET.Element, way: str) -> None:
    """Write a tie on a note the way the engine does: <tie> for the sound, <tied> for the drawing."""
    if _has(note, "tie", way):
        return
    duration = note.find("duration")
    note.insert(list(note).index(duration) + 1 if duration is not None else 0, ET.Element("tie", type=way))
    notations = note.find("notations")
    if notations is None:
        notations = ET.SubElement(note, "notations")
    notations.insert(0, ET.Element("tied", type=way))


def _curves(event: list[ET.Element], way: str) -> list[tuple[ET.Element, ET.Element, ET.Element]]:
    """The curves of this way that the engine left unexplained on the notes of a chord: (note, its notations, the curve)."""
    return [(note, notations, slur) for note in event if _pitch_of(note) is not None
            for notations in note.findall("notations") for slur in notations.findall("slur") if slur.get("type") == way]


def _tie_across(before: list[ET.Element], after: list[ET.Element]) -> bool:
    """A curve leaves a note and reaches the very next notes of the voice, but at another
    notehead of that chord than the one of the same pitch (the engine reads where a curve
    ends less exactly than where it begins). The note it leaves is struck in the next chord
    too: then that note is held, a tie. The same the other way round."""
    leaving, reaching = _curves(before, "start"), _curves(after, "stop")
    if not leaving or not reaching:
        return False
    pairs = [(note, other) for note, _, _ in leaving for other in after if _pitch_of(other) == _pitch_of(note)]
    pairs += [(other, note) for note, _, _ in reaching for other in before if _pitch_of(other) == _pitch_of(note)]
    if not pairs:
        return False
    for first, second in pairs:
        _tie(first, "start")
        _tie(second, "stop")
    for _, notations, slur in leaving + reaching:  # the curve is explained now
        notations.remove(slur)
    return True


def mend_ties(musicxml: str) -> str:
    """The engine's file with the ties it leaves out.

    The engine reads a tie and a slur as the same curve, at the one notehead the curve touches,
    and calls it a tie when a note and the very next note of its voice have the same pitch
    and the curve leaves the one and reaches the other. Two things get lost that way:

    - A chord tied to the same chord: the curve was read at one notehead (seldom at all), so
      one key was held and the others struck again. Here, when there is such a tie between
      two neighbouring chords of a voice, every other pitch that both chords have is tied
      as well. (A chord in which one note is held and another, which the next chord has
      too, is meant to be struck again is read wrongly by this; that is rare in print.)
    - A curve read at different noteheads of the two chords it joins (see _tie_across).
    - A tie over the end of the page: the curve leaves the last note of a voice and nothing
      follows on this page, or it reaches the first note and nothing comes before. Such an open
      curve is kept as a tie "start" on the last notes and "stop" on the first ones, for all
      notes of that chord. Whether it is a tie is known only when the pages are joined: it is
      one where the note before ends exactly where a note of the same pitch begins (see
      docs/accompaniment-format.md, section 8). Otherwise it was a slur and means nothing.

    Nothing else in the file is touched. A file that cannot be read is given back as it is.
    """
    try:
        root = ET.fromstring(musicxml.encode("utf-8"))
    except ET.ParseError:
        return musicxml
    changed = False
    for part in root.iter("part"):
        measures = part.findall("measure")
        previous: dict[tuple[str, str], list[ET.Element]] = {}
        opening: dict[tuple[str, str], list[ET.Element]] = {}
        closing: dict[tuple[str, str], list[ET.Element]] = {}
        for measure in measures:
            events: list[list[ET.Element]] = []
            for note in measure.findall("note"):
                if note.find("grace") is not None:
                    continue
                if note.find("chord") is not None and events:
                    events[-1].append(note)
                else:
                    events.append([note])
            for event in events:
                voice = (event[0].findtext("staff", "1"), event[0].findtext("voice", "1"))
                before = previous.get(voice)
                previous[voice] = event
                if measure is measures[0] and voice not in opening:
                    opening[voice] = event
                if measure is measures[-1]:
                    closing[voice] = event
                if before is None:
                    continue
                changed = _tie_across(before, event) or changed
                held = {_pitch_of(note) for note in before if _has(note, "tie", "start")} \
                    & {_pitch_of(note) for note in event if _has(note, "tie", "stop")}
                held.discard(None)
                if not held:
                    continue
                for first in before:
                    pitch = _pitch_of(first)
                    if pitch is None or pitch in held:
                        continue
                    for second in event:
                        if _pitch_of(second) == pitch:
                            _tie(first, "start")
                            _tie(second, "stop")
                            changed = True
                            break
        # What is still unexplained at the two ends of the page may go on over the page turn.
        for way, events in (("stop", opening.values()), ("start", closing.values())):
            for event in events:
                if any(_pitch_of(note) is not None and _has(note, "slur", way) for note in event):
                    for note in event:
                        if _pitch_of(note) is not None and not _has(note, "tie", way):
                            _tie(note, way)
                            changed = True
    if not changed:
        return musicxml
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode")


def fill_rest_measures(musicxml: str) -> str:
    """The engine's file with every measure of nothing but rests made as long as the time says.

    A whole rest fills its measure whatever the time signature is, but the engine reads the
    rest itself and sometimes gives it the wrong length: on a photo of a hymn in 4/4 two
    whole-rest measures came back as dotted half rests, three beats each, and everything
    after them came a beat early. So in a measure where every staff and voice of every part
    of the score has exactly one rest and nothing else, those rests become measure rests of
    the full length. The whole score is looked at, not one part at a time: when one part
    sings a short pickup and another only rests through it, that short rest is a real one,
    and stretching it would put the resting part a measure's worth behind the others.
    A measure with any note in any part, a second rest in one voice, or a <forward> is not
    touched. Nothing else in the file is touched. A file that cannot be read is given back as it is.
    """
    try:
        root = ET.fromstring(musicxml.encode("utf-8"))
    except ET.ParseError:
        return musicxml
    # For every part, its measures in order, each with its rests and its full length,
    # or None where the measure is not one of nothing but rests.
    found: list[list[tuple] | None] = []
    for part in root.iter("part"):
        divisions, beats, beat_type = 1, 4, 4
        rows = []
        for measure in part.findall("measure"):
            for attributes in measure.findall("attributes"):
                try:
                    divisions = int(attributes.findtext("divisions") or divisions)
                    time = attributes.find("time")
                    if time is not None and time.findtext("beats") and time.findtext("beat-type"):
                        beats, beat_type = int(time.findtext("beats")), int(time.findtext("beat-type"))
                except ValueError:
                    pass
            rows.append(None)
            notes = [note for note in measure.findall("note") if note.find("grace") is None]
            if not notes or measure.find("forward") is not None:
                continue
            if any(note.find("rest") is None or note.find("chord") is not None or note.find("duration") is None
                   for note in notes):
                continue
            voices = [(note.findtext("staff", "1"), note.findtext("voice", "1")) for note in notes]
            if len(set(voices)) != len(voices):
                continue  # two rests in one voice: a measure the engine split, not one rest misread
            full = Fraction(divisions * beats * 4, beat_type)
            if full.denominator != 1:
                continue
            rows[-1] = (measure, notes, str(full.numerator))
        found.append(rows)
    changed = False
    for index in range(max((len(rows) for rows in found), default=0)):
        here = [rows[index] if index < len(rows) else None for rows in found]
        if any(row is None for row in here):
            continue  # some part sings in this measure (or has no such measure): its rests are real
        if all(note.findtext("duration") == length for _, notes, length in here for note in notes):
            continue
        for measure, notes, length in here:
            for note in notes:
                note.find("rest").set("measure", "yes")
                note.find("duration").text = length
                for name in ("type", "dot"):
                    for mark in note.findall(name):
                        note.remove(mark)
            for backup in measure.findall("backup"):
                if backup.find("duration") is not None:
                    backup.find("duration").text = length
        changed = True
    if not changed:
        return musicxml
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode")


def _parse(path: str, text: str | None = None):
    if text is None:
        with open(path, encoding="utf-8") as source:
            text = source.read()
    text = fill_rest_measures(mend_ties(text))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # music21 normally keeps a parsed copy of every file in the temp folder.
        # That would leave the user's score on this machine, so it is given the text, not the file.
        reader = m21.converter.Converter()
        reader.parseData(text, format="musicxml")
        return reader.stream


ACCOMPANIMENT_VERSION = 1


def _accompaniment(path: str, starts: list[int], measures: list[dict], sung: set[int]) -> dict | None:
    """The piano under the choir, as notes to play along (see docs/accompaniment-format.md).

    `path` is the file reader.py wrote for the piano: two parts, the upper staff and the
    lower one. They are read apart from the choir, so they are laid over the choir's
    measures: in every line of music the piano's first measure is the choir's first, the
    second the second, and so on. What the piano has beyond the choir's last measure of a
    line is left out. Every note of a chord is kept (for singers only the top and the
    bottom of a staff are). `starts` is the number of the first measure of every line,
    `measures` the measures of the page, `sung` the numbers of those somebody sings in.
    None when the file does not fit the page.
    """
    with open(path, encoding="utf-8") as source:
        lines_of = staff_measures(source.read())
    hands = list(_parse(path).parts)
    if len(hands) != 2 or len(lines_of) != 2:
        return None
    ends = starts[1:] + [len(measures) + 1]
    found: dict[tuple, dict] = {}
    for hand, (staff, lines) in enumerate(zip(hands, lines_of)):
        if len(lines) != len(starts):
            continue  # this staff was not read line for line like the choir: better silent than out of step
        numbers = {}
        for line, own in enumerate(lines):
            for place, number in enumerate(own):
                if starts[line] + place < ends[line]:
                    numbers[number] = starts[line] + place
        for measure in staff.getElementsByClass(m21.stream.Measure):
            if measure.number not in numbers:
                continue
            entry = measures[numbers[measure.number] - 1]
            for stream in list(measure.voices) or [measure]:
                for element in stream.notesAndRests:
                    offset, length = _num(element.offset), _num(element.quarterLength)
                    if element.isRest or length <= 0:  # a grace note has no length: left out
                        continue
                    if entry["number"] in sung:
                        # The singers' measure decides how long the measure is: nothing of the piano runs past it.
                        if offset >= entry["length"]:
                            continue
                        length = min(length, _num(entry["length"] - offset))
                    # A tie belongs to one key. In a chord every key has its own (the chord's own
                    # `tie` is that of any one of its keys, and would be given to keys struck again).
                    keys = list(element.notes) if element.isChord else [element]
                    for struck in keys:
                        pitch = struck.pitch
                        note = {
                            "measure": entry["number"], "beat": offset + 1, "onset": _num(entry["start"] + offset),
                            "duration": length, "midi": pitch.midi, "name": pitch.nameWithOctave,
                            "tie": struck.tie.type if struck.tie else None, "hand": hand,
                        }
                        key = (note["measure"], note["beat"], note["midi"])
                        # The same key struck twice at the same moment sounds once, for the longer time.
                        if key not in found or found[key]["duration"] < length:
                            found[key] = note
    notes = sorted(found.values(), key=lambda note: (note["onset"], note["hand"], -note["midi"]))
    return {"version": ACCOMPANIMENT_VERSION, "scope": "page", "instrument": "piano", "notes": notes}


def _late(staves: list, maps: list[dict[int, int]]) -> list[int]:
    """The measures in which a staff very likely lost its first note to a rest.

    Words printed close under a staff run into its noteheads, and the engine then reads a
    rest where the first note of a measure stands. Told from the rhythm alone: the staff
    starts the measure with a rest, another staff sings on the first beat, and from the end
    of that rest on the two have their notes at exactly the same moments, three or more of
    them. A voice that really waits one note and then moves with the others looks the same
    and is marked too; that is why it is only a measure to look at.
    """
    seen: list[dict[int, tuple[list[float], float]]] = []
    for staff, numbers in zip(staves, maps):
        own = {}
        for measure in staff.getElementsByClass(m21.stream.Measure):
            if measure.number not in numbers:
                continue
            onsets, rest = set(), 0.0
            for stream in list(measure.voices) or [measure]:
                for element in stream.notesAndRests:
                    if not element.isRest:
                        onsets.add(_num(element.offset))
                    elif _num(element.offset) == 0:
                        rest = max(rest, _num(element.quarterLength))
            own[numbers[measure.number]] = (sorted(onsets), rest)
        seen.append(own)
    late = set()
    for index, own in enumerate(seen):
        for number, (onsets, rest) in own.items():
            if len(onsets) < 3 or not rest or onsets[0] != rest:
                continue
            for other_index, other in enumerate(seen):
                beside = other.get(number, ([], 0.0))[0]
                if other_index != index and beside[:1] == [0.0] and beside[1:] == onsets:
                    late.add(number)
    return sorted(late)


def _choir_song(staves: list, layout: dict, musicxml: str, time_sig, sharps: int, beats_per_measure: float,
                piano: str | None = None) -> dict | None:
    """A page of a choir piece with piano: one read part for each sung staff, top to bottom.

    Every staff gives two lines of notes, an upper and a lower singer, also where it is
    not divided (both then sing the same). None when the file does not fit the layout.
    """
    numbering = shared_numbers(staff_measures(musicxml))
    if len(staves) != layout.get("slots") or numbering is None or len(numbering[0]) != len(staves):
        return None
    maps, starts, odd = numbering

    # Per measure of the song: how long each staff makes it, and whether anybody sings in it.
    total = max((max(numbers.values()) for numbers in maps if numbers), default=0)
    lengths: list[list[float]] = [[] for _ in range(total + 1)]
    for staff, numbers in zip(staves, maps):
        for measure in staff.getElementsByClass(m21.stream.Measure):
            if measure.number not in numbers or not measure.recurse().notes:
                continue
            streams = list(measure.voices) or [measure]
            lengths[numbers[measure.number]].append(max((_num(s.highestTime) for s in streams), default=0.0))
    measures, start = [], 0.0
    for number in range(1, total + 1):
        # Where nobody sings it is the piano's measure, which is a full one whatever rests
        # were read in the sung staves; so it is never a problem nor a pickup either.
        length = max(lengths[number], default=beats_per_measure)
        measures.append({"number": number, "start": start, "length": length})
        start = _num(start + length)
    for number, key in _keys_inside(key_changes(musicxml), maps, sharps, staff_measures(musicxml)).items():
        if 1 <= number <= total:
            measures[number - 1]["key"] = {"sharps": key}
    problems = _problems(measures, beats_per_measure)
    # Measures to look at for another reason than their length:
    # "staves": the sung staves were read with different numbers of measures in this line of
    #   music, and a staff has nothing for this measure (counted from the left when the places
    #   are not known: the first measure that not every staff has);
    # "late": a staff starts this measure with a rest and then moves exactly with another staff
    #   (see _late): a first note taken for a rest;
    # "rest": a rest carries a tie or a slur there, which no rest has in print: a note read as a rest.
    doubts = [{"measure": number, "reason": "staves"} for number in odd]
    marked = set(odd)
    rests = {numbers[number] for numbers, found in zip(maps, curved_rests(musicxml)) for number in found if number in numbers}
    for reason, numbers in (("rest", sorted(rests)), ("late", _late(staves, maps))):
        doubts += [{"measure": number, "reason": reason} for number in numbers if number not in marked]
        marked.update(numbers)
    doubts.sort(key=lambda doubt: doubt["measure"])
    for doubt in doubts:
        # Each is also marked like any other measure to look at, for an app that knows only "problems".
        if not any(problem["measure"] == doubt["measure"] for problem in problems):
            entry = measures[doubt["measure"] - 1]
            problems.append({"measure": doubt["measure"], "expected": beats_per_measure, "actual": entry["length"]})
    problems.sort(key=lambda problem: problem["measure"])

    parts, described = [], []
    for index, (staff, numbers) in enumerate(zip(staves, maps)):
        lines = _staff_voices(staff)
        if len(lines) == 1:
            lines.append([dict(note) for note in lines[0]])

        def shape(notes: list[dict]) -> list[tuple]:
            return [(n["measure"], n["beat"], n["midi"], n["duration"]) for n in notes]

        signs = [clef.sign for clef in staff.recurse().getElementsByClass(m21.clef.Clef) if clef.sign in ("G", "F")]
        clef = signs[0] if signs else "G"
        if len(set(signs)) > 1:
            # The staff changes clef on this page (the men written in the treble clef for a while).
            # The app tells staves apart by clef, so it gets the one the staff has in the piece:
            # the bass clef for the lowest staff, the treble clef for any other.
            clef = "F" if index == len(staves) - 1 and len(staves) > 1 else "G"
        described.append({"clef": clef, "label": "", "divided": shape(lines[0]) != shape(lines[1])})
        for line, notes in enumerate(lines):
            part_id = f"P{len(parts) + 1}"
            kept = []
            for note in notes:
                if note["measure"] not in numbers:
                    continue
                note["measure"] = numbers[note["measure"]]
                # Counted from the common measures, so the staves stay together.
                note["onset"] = _num(measures[note["measure"] - 1]["start"] + note["beat"] - 1)
                note["id"] = f"{part_id}{len(kept)}"
                kept.append(note)
            parts.append({"id": part_id, "staff": index, "line": line, "notes": kept})

    pickup = 0.0
    if measures and 0 < measures[0]["length"] < beats_per_measure:
        pickup = measures[0]["length"]
    song = {
        "formatVersion": FORMAT_VERSION,
        "title": "",
        "key": {"sharps": sharps},
        "time": {"beats": time_sig.numerator, "beatType": time_sig.denominator},
        "timeKnown": time_is_printed(musicxml),
        "tempo": DEFAULT_TEMPO,
        "pickup": pickup,
        "measures": measures,
        "parts": parts,
        "problems": problems,
        "layout": "choir",
        "staves": described,
    }
    if doubts:
        song["doubts"] = doubts
    if piano:
        # The piano is kept apart from the sung parts, in a field of its own: an app that does
        # not know it sees the page exactly as before. It is an extra, never worth losing the page for.
        try:
            sung = {note["measure"] for part in parts for note in part["notes"]}
            played = _accompaniment(piano, starts, measures, sung)
            if played is not None:
                song["accompaniment"] = played
        except Exception:
            pass
    return song


# --- The key and the time of the whole page, from the majority of its music ---------------------

_FIFTHS = re.compile(r"(<key\b[^>]*>\s*<fifths>\s*)(-?\d+)(\s*</fifths>)")


def settle_keys(musicxml: str) -> str:
    """The file with the key signature the page starts in put right when only its first line shows it.

    The engine reads the signature at the start of every line of every staff on its own, and
    writes it where it changes. The key of the page is the one its first line starts in, so a
    first line read with a sharp too few (or with the signature of a slice of the neighbouring
    page in front of it) gave the whole song a wrong key. A staff whose first line shows another
    key than its next two lines, which agree, takes theirs: on a page of one staff, or when the
    other staves do not show that first key too (every staff showing it is a key that really
    changes, and stays). Signatures later on the page are left alone: a key changed for one line
    is not believed anyway (see _keys_inside). Nothing else in the file is touched."""
    try:
        bodies = list(re.finditer(r"<part\s[^>]*>.*?</part>", musicxml, flags=re.S))
        found = []  # per part: (where the first line's <fifths> value is, its key, the key of lines 2 and 3)
        for part in bodies:
            body = part.group(0)
            lines: list[list[re.Match]] = [[]]
            for measure in _MEASURE.finditer(body):
                if "new-system" in measure.group(2) and lines[-1]:
                    lines.append([])
                lines[-1].append(measure)
            keys, now, first_place = [], None, None
            for index, line in enumerate(lines[:3]):
                key = _FIFTHS.search(line[0].group(2)) if line else None
                if key:
                    now = int(key.group(2))
                    if index == 0:
                        first_place = (part.start() + line[0].start(2) + key.start(2), part.start() + line[0].start(2) + key.end(2))
                keys.append(now)
            if len(keys) == 3 and first_place and keys[0] != keys[1] == keys[2]:
                found.append((first_place, keys[0], keys[1]))
            else:
                found.append(None)
        starts = []
        for part in bodies:
            key = _FIFTHS.search(part.group(0))
            starts.append(int(key.group(2)) if key else None)
        if len(bodies) > 1 and len(set(starts)) == 1:
            return musicxml  # every staff starts in that key
        result, last = [], 0
        for entry in found:
            if entry is None:
                continue
            (begin, end), _, settled = entry
            result += [musicxml[last:begin], str(settled)]
            last = end
        return "".join(result) + musicxml[last:] if result else musicxml
    except Exception:  # never worth losing the page for
        return musicxml


_PRINTED_TIME = re.compile(r"<time\b[^>]*>\s*<beats>(\d+)</beats>\s*<beat-type>(\d+)</beat-type>")


def printed_times(musicxml: str) -> list[tuple[int, int]]:
    """Every time signature the engine really read on the page (see time_is_printed), all staves."""
    found = []
    for block in _ATTRIBUTES.findall(musicxml):
        if "<divisions>" in block:
            continue
        found += [(int(beats), int(beat_type)) for beats, beat_type in _PRINTED_TIME.findall(block)]
    return found


def _compound(staves: list) -> bool:
    """Do the notes of measures three quarters long move in two dotted quarters (6/8) rather
    than in three quarters (3/4)? In 6/8 a note of a quarter or longer starts on the first or
    the fourth eighth, never on the third or fifth; in 3/4 it starts on any beat."""
    compound = simple = 0
    for staff in staves:
        for measure in staff.getElementsByClass(m21.stream.Measure):
            for stream in list(measure.voices) or [measure]:
                for element in stream.notes:
                    offset, length = _num(element.offset) % 3, _num(element.quarterLength)
                    if length < 1:
                        continue
                    if offset == 1.5:
                        compound += 1
                    elif offset in (1.0, 2.0):
                        simple += 1
    return compound >= 3 and compound > 2 * simple


_FROM_LENGTH = {1.5: (3, 8), 2.0: (2, 4), 3.0: (3, 4), 4.0: (4, 4), 4.5: (9, 8), 5.0: (5, 4), 6.0: (6, 4)}


def song_time(musicxml: str, staves: list, made_up) -> m21.meter.TimeSignature:
    """The time signature of the page, from the majority of its music.

    A signature the engine read on any staff counts first, the one most staves show. With none
    read, the engine makes one up from the lengths of the measures and does not tell 6/8 from
    3/4: the measures are then looked at here. When most of them have one length, that length
    decides, and the rhythm tells a compound time (6/8, 9/8, 12/8) from a simple one."""
    printed = printed_times(musicxml)
    if printed:
        counts: dict[tuple[int, int], int] = {}
        for sign in printed:
            counts[sign] = counts.get(sign, 0) + 1
        beats, beat_type = max(counts, key=lambda sign: (counts[sign], -printed.index(sign)))
        return m21.meter.TimeSignature(f"{beats}/{beat_type}")
    lengths: dict[float, int] = {}
    total = 0
    for staff in staves:
        measures = list(staff.getElementsByClass(m21.stream.Measure))
        for measure in measures[1:-1]:  # the first and the last may be short on purpose
            if not measure.recurse().notes:
                continue
            streams = list(measure.voices) or [measure]
            length = max((_num(s.highestTime) for s in streams), default=0.0)
            lengths[length] = lengths.get(length, 0) + 1
            total += 1
    if not total:
        return made_up
    length = max(lengths, key=lambda value: lengths[value])
    if lengths[length] < 0.6 * total or length not in _FROM_LENGTH:
        return made_up
    beats, beat_type = _FROM_LENGTH[length]
    if length in (3.0, 4.5, 6.0) and _compound(staves):
        beats, beat_type = {3.0: (6, 8), 4.5: (9, 8), 6.0: (12, 8)}[length]
    if (beats, beat_type) == (made_up.numerator, made_up.denominator):
        return made_up
    return m21.meter.TimeSignature(f"{beats}/{beat_type}")


# --- A hymnal page grouped by reader.py (see page.py) ----------------------------------------------


def _same_line(a: list[dict], b: list[dict]) -> bool:
    """Two lines of notes that are the same melody read twice."""
    if len(a) < 8 or len(b) < 8:
        return False
    first = {(note["onset"], note["midi"]) for note in a}
    second = {(note["onset"], note["midi"]) for note in b}
    return len(first & second) >= 0.9 * max(len(first), len(second))


def without_copies(lines: list[list[dict]]) -> list[list[dict]]:
    """The lines of notes with a melody that was read twice (as two voices of one staff, say) kept once."""
    kept: list[list[dict]] = []
    for line in lines:
        if not any(_same_line(other, line) for other in kept):
            kept.append(line)
    return kept


def _is_bass_staff(staff: m21.stream.Part) -> bool:
    signs = [clef.sign for clef in staff.recurse().getElementsByClass(m21.clef.Clef) if clef.sign in ("G", "F")]
    return bool(signs) and signs.count("F") * 2 > len(signs)


def _hymn_lines(staves: list, hymn: dict, musicxml: str) -> tuple[list[list[dict]], list[str]] | None:
    """The voices of a hymnal page that reader.py grouped itself, and their names.

    "choir": a treble staff for soprano and alto over a bass staff for tenor and bass, also where a
    staff is not divided (both then sing the same) and where a system shows the melody alone: there
    only the soprano sings it (the melody of the verses is the soprano's; the others rest).
    "parts": one line per staff (a melody and a harmony). "melody": one staff; a melody read twice
    is kept once. None when the file does not fit what reader.py noted."""
    voices = hymn.get("voices")
    if voices == "choir" and len(staves) == 2 and not _is_bass_staff(staves[1]):
        voices = "parts"  # no choir without a bass staff: a melody and a harmony
    if voices == "choir" and len(staves) == 2:
        upper, lower = _staff_voices(staves[0]), _staff_voices(staves[1])
        if len(upper) == 1:
            upper.append([dict(note) for note in upper[0]])
        if len(lower) == 1:
            lower.append([dict(note) for note in lower[0]])
        # The page names one men's voice alone ("Tenor" at the bass staff, no bass) and that staff is
        # one line all the way: three voices, and the other man is not given the same notes to sing.
        same = [(n["measure"], n["onset"], n["midi"]) for n in lower[0]] == [(n["measure"], n["onset"], n["midi"]) for n in lower[1]]
        if same and hymn.get("men") == "tenor":
            lower[1] = []
        elif same and hymn.get("men") == "bass":
            lower[0] = []
        alone: set[int] = set()
        try:
            lines = staff_measures(musicxml)[0]
            systems = hymn.get("systems") or []
            if len(lines) == len(systems):
                for line, system in zip(lines, systems):
                    if system.get("melody"):
                        alone.update(int(number) for number in line)
        except Exception:
            alone = set()
        alto = [note for note in upper[1] if note["measure"] not in alone]
        return [upper[0], alto, lower[0], lower[1]], list(PART_IDS)
    if voices == "parts" and len(staves) >= 2:
        lines = [(_staff_voices(staff) or [[]])[0] for staff in staves]
        lines = [line for line in lines if line]  # a staff with no note is no part
        if not lines:
            return None
        return lines, [f"P{index + 1}" for index in range(len(lines))]
    if voices == "melody" and len(staves) == 1:
        lines = without_copies([line for line in _staff_voices(staves[0]) if line])
        return lines, [f"P{index + 1}" for index in range(len(lines))]
    return None


def _notes_together(staff: m21.stream.Part) -> dict:
    """What layout.piano_solo wants to know of one staff: at every moment a note starts, how many
    different notes start there, and the lowest and highest note of the staff."""
    together: list[int] = []
    pitches: list[int] = []
    moments: list[tuple[int, float]] = []
    for index, measure in enumerate(staff.getElementsByClass(m21.stream.Measure)):
        starts: dict[float, set[int]] = {}
        for stream in list(measure.voices) or [measure]:
            for element in stream.notesAndRests:
                if not element.isRest:
                    starts.setdefault(_num(element.offset), set()).update(pitch.midi for pitch in element.pitches)
        for offset, notes in starts.items():
            together.append(len(notes))
            pitches.extend(notes)
            moments.append((index, offset))
    # "moments": when notes start on this staff (measure counted from 0, place in the measure).
    return {"together": together, "low": min(pitches, default=0), "high": max(pitches, default=0), "moments": moments}


def musicxml_to_song(path: str, layout: dict | None = None, seen: dict | None = None, piano: str | None = None,
                     kind: str | None = None,
                     hymn: dict | None = None) -> dict:
    """`layout` is what reader.py left next to the file for a choir page with piano
    (None for every other page, which is then read as it always was).

    `piano` is the file reader.py wrote for the piano of such a choir page (None when it
    wrote none). Its notes go into the answer as "accompaniment"; it is looked at for a
    choir page only, and nothing else in the answer changes with it.

    `seen` is given for such another page when it might be a piano piece with no singers:
    {"joins": how its staves are joined, "words": the most words to sing between two staves}.
    When layout.piano_solo is sure of it, the answer says "layout": "piano"; everything else
    in the answer is what it always was, so an app that does not know the word loses nothing.

    `hymn` is what reader.py noted for a hymnal page it grouped itself (see page.py): its voices
    are then named from that (S, A, T, B for a choir on a treble and a bass staff)."""
    choir = bool(layout and layout.get("kind") == "choir")
    with open(path, encoding="utf-8") as source:
        musicxml = source.read()
    if not choir:
        # A choir page with piano keeps every key the engine read: its keys are checked
        # staff by staff there (see _keys_inside), and a real change is not rewritten.
        musicxml = settle_keys(musicxml)
    score = _parse(path, musicxml)

    staves = list(score.parts)
    if not staves:
        raise ValueError("no staff found in the recognised score")

    first = staves[0].flatten()
    time_sigs = first.getElementsByClass(m21.meter.TimeSignature)
    key_sigs = first.getElementsByClass(m21.key.KeySignature)
    time_sig = time_sigs[0] if time_sigs else m21.meter.TimeSignature("4/4")
    if not choir:  # a choir page with piano keeps the time of its first staff, as always
        try:
            time_sig = song_time(musicxml, staves, time_sig)
        except Exception:  # the first staff's, as always
            pass
    sharps = key_sigs[0].sharps if key_sigs else 0
    beats_per_measure = _num(time_sig.barDuration.quarterLength)

    if choir:
        song = _choir_song(staves, layout, musicxml, time_sig, sharps, beats_per_measure, piano)
        if song is not None:
            return without_empty_notes(song, beats_per_measure)

    named = None
    if hymn and hymn.get("kind") == "hymn":
        try:
            named = _hymn_lines(staves, hymn, musicxml)
        except Exception:  # read as any other page
            named = None
    if named is not None:
        lines, ids = named
    else:
        lines = []
        for staff in staves:
            lines.extend(_staff_voices(staff))
        # A line with no notes at all (an empty staff, or a stray one the engine found) is no voice:
        # left in, it turned four real voices into P1..P5 and the app drew five staves.
        lines = [line for line in lines if line] or lines[:1]
        if len(lines) != 4:
            # A melody read twice is two voices of one staff: copies are looked for within a
            # staff only (two staves that sing the same are both kept, as printed).
            kept = []
            for staff in staves:
                kept.extend(without_copies([line for line in _staff_voices(staff) if line]))
            lines = kept or lines[:1]
        ids = [PART_IDS[index] if len(lines) == 4 else f"P{index + 1}" for index in range(len(lines))]

    parts = []
    for index, notes in enumerate(lines):
        part_id = ids[index]
        for number, note in enumerate(notes):
            note["id"] = f"{part_id}{number}"
        parts.append({"id": part_id, "notes": notes})

    measures, problems = _measure_table(staves[0], beats_per_measure)
    by_number = {measure["number"]: measure for measure in measures}
    for number, key in _keys_inside(key_changes(musicxml), None, sharps, staff_measures(musicxml)).items():
        if number in by_number and by_number[number] is not measures[0]:
            by_number[number]["key"] = {"sharps": key}
    pickup = 0.0
    if measures and 0 < measures[0]["length"] < beats_per_measure:
        pickup = measures[0]["length"]

    song = {
        "formatVersion": FORMAT_VERSION,
        "title": "",
        "key": {"sharps": sharps},
        "time": {"beats": time_sig.numerator, "beatType": time_sig.denominator},
        # Whether the time signature is printed on this page, or was made up by the engine.
        "timeKnown": time_is_printed(musicxml),
        "tempo": DEFAULT_TEMPO,
        "pickup": pickup,
        "measures": measures,
        "parts": parts,
        "problems": problems,
    }
    try:
        # `kind`: what the person said the score is, before it was read ("piano": nobody sings,
        # "sing": it is sung); then nothing is judged here.
        if kind == "piano" and not layout:
            song["layout"] = "piano"
        elif kind != "sing" and seen and piano_solo(seen.get("joins"), seen.get("words"), [_notes_together(staff) for staff in staves]):
            song["layout"] = "piano"
    except Exception:  # a doubt is never worth losing the page for: it stays a hymn
        pass
    song = without_empty_notes(song, beats_per_measure)
    return song if song.get("layout") == "piano" else without_empty_end(song)


def without_empty_end(song: dict) -> dict:
    """The page without what a staff that is not there (the back of the page showing through, a
    shadow) left at its end when it was read as a line of music of its own, with the key or time
    misread on it. After the page's last sung measure:
      - measures in which no part sings a note: two or more, or even one that carries a key or time
        signature (a measure or two of rests at the end of a page without one stays);
      - or, after a full last measure, a run of two or more that begins with a key or time signature
        and whose measures are each empty or a sliver (a quarter of a measure or less, a stray note
        or two in it: what the engine makes of a staff with nothing on it).
    Only on a page whose measures are nearly all sung, and the run is shorter than the sung part.
    Not for a choir page with piano, whose choir may rest at the end while the piano plays on."""
    measures = song.get("measures") or []
    notes_in: dict[int, int] = {}
    for part in song.get("parts", []):
        for note in part["notes"]:
            notes_in[note["measure"]] = notes_in.get(note["measure"], 0) + 1
    if not measures or not notes_in:
        return song
    time = song.get("time") or {}
    full = (time.get("beats") or 4) * 4 / (time.get("beatType") or 4)
    changes = lambda measure: bool(measure.get("key") or measure.get("time"))  # noqa: E731

    def cut(at: int) -> dict:  # keep measures[:at]
        last = measures[at - 1]["number"]
        song["measures"] = measures[:at]
        for part in song.get("parts", []):
            part["notes"] = [note for note in part["notes"] if note["measure"] <= last]
        for field in ("problems", "doubts"):
            if isinstance(song.get(field), list):
                song[field] = [entry for entry in song[field] if not isinstance(entry, dict) or entry.get("measure", 0) <= last]
        return song

    def mostly_sung(at: int, run: int) -> bool:
        before = measures[:at]
        sung = sum(1 for measure in before if measure["number"] in notes_in)
        return before and run < sung and sung >= 0.75 * len(before)

    # Empty measures at the end.
    at = len(measures)
    while at > 0 and measures[at - 1]["number"] not in notes_in:
        at -= 1
    run = len(measures) - at
    if run and at and mostly_sung(at, run) and (run >= 2 or any(changes(m) for m in measures[at:])):
        return cut(at)
    # Slivers after a full last measure, beginning with a signature.
    at = len(measures)
    while at > 0 and (measures[at - 1]["number"] not in notes_in or measures[at - 1]["length"] <= full / 4 + 1e-6):
        at -= 1
    run = len(measures) - at
    if (run >= 2 and at and changes(measures[at]) and abs(measures[at - 1]["length"] - full) < 1e-6
            and measures[at - 1]["number"] in notes_in and mostly_sung(at, run)):
        return cut(at)
    return song


def without_empty_notes(song: dict, beats_per_measure: float) -> dict:
    """The song with no note of no length (the engine sometimes gives the last note of a measure
    none): such a note that ends its measure lasts to the end of the measure, any other is left out."""
    starts = {measure["number"]: measure for measure in song.get("measures", [])}
    for part in song.get("parts", []):
        notes = part["notes"]
        if all(note["duration"] > 0 for note in notes):
            continue
        kept = []
        for index, note in enumerate(notes):
            if note["duration"] <= 0:
                later = [other for other in notes[index + 1:] if other["measure"] == note["measure"]]
                measure = starts.get(note["measure"])
                full = max(measure["length"], beats_per_measure) if measure else beats_per_measure
                rest = _num(full - (note["beat"] - 1))
                if later or rest <= 0:
                    continue
                note["duration"] = rest
            kept.append(note)
        for number, note in enumerate(kept):
            note["id"] = f"{part['id']}{number}"
        part["notes"] = kept
    return song


def without_note_from_open_tie(song: dict) -> dict:
    """The song without the note the engine makes of a tie that comes from nowhere.

    Where an ending begins ("2.", "Final") the note that is held over from the line before has a
    short curve drawn in front of it, coming from nothing. The engine sometimes reads that curve as
    a note of its own, of the same pitch and length, tied to the real one; in a staff where it reads
    no such note it puts a rest of that length there, so that every staff of the measure is too long
    by the same amount. Such a measure is put right: the made-up note and the rests go, and what
    follows moves up. Only when every part of the measure begins that way and one of them has the
    tied pair; any other measure that is too long is left as it was read."""
    if song.get("layout") == "piano" or song.get("accompaniment") or not song.get("problems"):
        return song
    near = lambda a, b: abs(a - b) < 1e-6  # noqa: E731
    for problem in list(song["problems"]):
        extra = _num(problem.get("actual", 0) - problem.get("expected", 0))
        measure = next((m for m in song.get("measures", []) if m["number"] == problem["measure"]), None)
        if extra <= 0 or measure is None or not near(measure["length"], problem["actual"]):
            continue
        made_up, fits = [], True
        for part in song.get("parts", []):
            inside = [note for note in part["notes"] if note["measure"] == measure["number"]]
            if not inside:
                continue
            first = inside[0]
            if first["onset"] - measure["start"] >= extra - 1e-6:
                continue  # a rest where the other staff has the made-up note
            second = inside[1] if len(inside) > 1 else None
            if (second and near(first["onset"], measure["start"]) and near(first["duration"], extra)
                    and near(second["duration"], extra) and near(second["onset"], first["onset"] + extra)
                    and first.get("midi") == second.get("midi") and first.get("tie") in ("start", "continue")
                    and second.get("tie") in ("stop", "continue") and not first.get("chord")):
                made_up.append((part, first, second))
            else:
                fits = False
        if not fits or not made_up:
            continue
        for part, first, second in made_up:
            held, on = first.get("tie") == "continue", second.get("tie") == "continue"
            second["tie"] = "continue" if held and on else "stop" if held else "start" if on else None
            if first.get("lyrics") and not second.get("lyrics"):
                second["lyrics"] = first["lyrics"]
            part["notes"].remove(first)
        for part in song.get("parts", []):
            for number, note in enumerate(part["notes"]):
                note["id"] = f"{part['id']}{number}"
                if note["measure"] >= measure["number"]:
                    note["onset"] = _num(note["onset"] - extra)
                    if note["measure"] == measure["number"]:
                        note["beat"] = _num(note["beat"] - extra)
        measure["length"] = _num(measure["length"] - extra)
        for later in song["measures"]:
            if later["number"] > measure["number"]:
                later["start"] = _num(later["start"] - extra)
        song["problems"].remove(problem)
    return song
