"""How reader.py puts the staves of a hymnal page into systems where the engine would get it wrong
(made-up staves and readings; nothing of a real page)."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import reader  # noqa: E402


def plan(*sizes):
    systems, start = [], 0
    for size in sizes:
        members = list(range(start, start + size))
        systems.append({"staves": members, "sung": members, "roles": {}})
        start += size
    return {"systems": systems, "slots": max(sizes), "voices": "parts" if max(sizes) > 2 else "choir", "descant": False,
            "uniform": len(set(sizes)) == 1}


def groups(*sizes):
    return [SimpleNamespace(staffs=[object()] * size) for size in sizes]


def test_the_engine_cutting_up_joined_systems_is_noticed():
    assert reader._splits_joined(plan(2, 2, 2, 2), groups(1, 1, 1, 1, 1, 1))
    assert not reader._splits_joined(plan(2, 2, 2, 2), groups(2, 2, 2, 2))
    # The engine joining more than the plan saw (a brace the joins missed) is left to the engine.
    assert not reader._splits_joined(plan(1, 1, 1, 1), groups(2, 2))
    # A page of single staves: nothing joined to cut up.
    assert not reader._splits_joined(plan(1, 1, 1), groups(1, 1, 1, 1))


def line(clef):
    return [SimpleNamespace(rhythm=clef), SimpleNamespace(rhythm="note_4")]


def readings_for(page, clefs):
    readings, number = [], 0
    for system in page["systems"]:
        read = {}
        for index in system["sung"]:
            read[index] = line(clefs[number])
            number += 1
        readings.append(read)
    return readings


def test_two_treble_and_bass_systems_taken_for_one_are_split():
    page = plan(2, 2, 4)
    clefs = ["clef_G2", "clef_F4"] * 4
    split, readings = reader._split_stacked(page, readings_for(page, clefs))
    assert [system["sung"] for system in split["systems"]] == [[0, 1], [2, 3], [4, 5], [6, 7]]
    assert split["slots"] == 2 and split["voices"] == "choir"
    assert [sorted(read) for read in readings] == [[0, 1], [2, 3], [4, 5], [6, 7]]


def test_a_real_system_of_four_is_left_alone():
    page = plan(4, 4)
    clefs = ["clef_G2", "clef_G2", "clef_G2", "clef_F4"] * 2
    assert reader._split_stacked(page, readings_for(page, clefs))[0] is page
    # Four staves that do not read treble, bass, treble, bass among treble-bass systems: left as it is.
    page = plan(2, 4)
    clefs = ["clef_G2", "clef_F4", "clef_G2", "clef_G2", "clef_G2", "clef_F4"]
    assert reader._split_stacked(page, readings_for(page, clefs))[0] is page


def two_staves():
    """A white picture with two staves' worth of space; the upper ends at y 100, the lower begins at y 200."""
    import numpy as np
    picture = np.full((300, 600), 255, np.uint8)
    grid = lambda top: [SimpleNamespace(x=x, y=[top + 10 * k for k in range(5)]) for x in (50, 550)]
    staff = lambda top: SimpleNamespace(average_unit_size=10.0, grid=grid(top))
    return picture, staff(60), staff(200)


def test_a_join_the_engine_believed_in_is_dropped_where_nothing_is_drawn():
    picture, upper, lower = two_staves()
    picture[105:125, 52:58] = 0          # the tail of a clef under the upper staff
    picture[150:170, 40:90] = 60         # a word between the staves
    assert not reader._drawn_between(picture, upper, lower, 55.0)


def test_a_thin_faint_line_between_two_staves_is_a_join():
    picture, upper, lower = two_staves()
    picture[100:200, 52:54] = 215        # thin and only a little darker than the paper
    assert reader._drawn_between(picture, upper, lower, 60.0)
    assert reader._drawn_between(None, upper, lower, 60.0)   # no picture: the engine is believed


def _score(*parts):
    import xml.etree.ElementTree as ET
    return ET.fromstring("<score-partwise>" + "".join(
        '<part id="P%d">%s</part>' % (index, "".join('<measure number="%d">%s</measure>' % (number, inside)
                                                    for number, inside in enumerate(measures, start=1)))
        for index, measures in enumerate(parts, start=1)) + "</score-partwise>")


def test_a_first_measure_with_nothing_in_it_is_taken_away():
    # A line that begins with a repeat sign: the engine writes clef, key and time as a measure of their own.
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>"
    start = "<attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
    score = _score([start, "<barline/>" + note, note], [start, note, note])
    assert reader._without_empty_start(score)
    for part in score.iter("part"):
        measures = part.findall("measure")
        assert [measure.get("number") for measure in measures] == ["1", "2"]
        assert measures[0][0].tag == "attributes" and measures[0].find("note") is not None
    # One part sings in the first measure: it is a real measure, and stays.
    score = _score([start, note], [start + note, note])
    assert not reader._without_empty_start(score)
    assert len(next(score.iter("part")).findall("measure")) == 2


def test_lines_of_music_the_fold_seems_to_join_are_kept_apart():
    # The fold of the book ran down beside every staff; the barlines say two systems of two.
    folded = {**plan(2, 2), "folded": True}
    assert reader._joins_apart(folded, groups(4))
    assert reader._joins_apart(folded, groups(2))
    assert not reader._joins_apart(folded, groups(2, 2))
    # Without a fold the engine's own grouping stands.
    assert not reader._joins_apart(plan(2, 2), groups(4))
