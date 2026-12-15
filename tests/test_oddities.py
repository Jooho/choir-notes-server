"""The readings that look wrong (app/oddities.py), on made-up songs."""
from app import oddities


def song(parts, measures=8, layout=None, musicxml=None):
    made = {"measures": [{"number": n, "start": 4.0 * (n - 1), "length": 4.0} for n in range(1, measures + 1)],
            "parts": [{"id": name, "notes": notes} for name, notes in parts]}
    if layout:
        made["layout"] = layout
    if musicxml:
        made["musicxml"] = musicxml
    return made


def notes(first, last, midi=67, per=4, lyrics=None):
    made = []
    for measure in range(first, last + 1):
        for beat in range(per):
            note = {"measure": measure, "beat": 1.0 + beat, "onset": 4.0 * (measure - 1) + beat, "midi": midi, "duration": 1.0}
            made.append(note)
    for note, words in zip(made, lyrics or []):
        if words:
            note["lyrics"] = {"1": words}
    return made


def satb(measures=8):
    return [("S", notes(1, measures, 67)), ("A", notes(1, measures, 62)), ("T", notes(1, measures, 55)), ("B", notes(1, measures, 48))]


def test_a_good_hymn_page_is_quiet():
    assert oddities.look(song(satb())) == []


def test_a_melody_alone_then_the_choir_is_quiet():
    parts = [("S", notes(1, 8, 67)), ("A", notes(5, 8, 62)), ("T", notes(5, 8, 55)), ("B", notes(5, 8, 48))]
    assert oddities.look(song(parts)) == []


def test_parts_that_could_not_be_named():
    parts = [(f"P{n}", notes(1, 8, 70 - 5 * n)) for n in range(1, 5)]
    assert {"measure": 1, "to": 8, "reason": "unnamed_parts"} in oddities.look(song(parts))
    # Two such parts (a melody and a harmony) are a normal page; a choir page with piano names its own.
    assert oddities.look(song(parts[:2])) == []
    assert not [d for d in oddities.look(song(parts, layout="choir")) if d["reason"] == "unnamed_parts"]


def test_a_piano_piece_has_no_voices_to_doubt():
    # Two lines in the right hand and one in the left, the second line of the right hand coming in late.
    parts = [("P1", notes(1, 8, 76)), ("P2", notes(5, 8, 72)), ("P3", notes(1, 8, 48))]
    assert {d["reason"] for d in oddities.look(song(parts))} >= {"unnamed_parts"}
    assert oddities.look(song(parts, layout="piano")) == []


def test_a_line_read_as_parts_of_its_own_beside_the_others():
    # The last line landed as two parts of their own, from measure 7 on, while the outer parts sing throughout.
    parts = [("P1", notes(1, 9, 67)), ("P2", notes(7, 9, 62)), ("P3", notes(7, 9, 55)), ("P4", notes(1, 9, 48))]
    found = oddities.look(song(parts, measures=9))
    assert {"measure": 7, "to": 9, "reason": "extra_parts"} in found


def test_an_inner_voice_taken_into_the_melody():
    melody = notes(1, 3, 67) + notes(4, 6, 57) + notes(7, 8, 67)
    parts = [("S", melody)] + satb()[1:]
    assert {"measure": 4, "to": 6, "reason": "low_melody"} in oddities.look(song(parts))
    # One low measure is music (a low ending), not a misreading.
    melody = notes(1, 7, 67) + notes(8, 8, 60)
    assert oddities.look(song([("S", melody)] + satb()[1:])) == []


def test_a_part_with_far_more_notes_than_the_others():
    parts = [("S", notes(1, 8, 67, per=8)), ("A", notes(1, 8, 62, per=3)), ("T", notes(1, 8, 55, per=3)), ("B", notes(1, 8, 48, per=3))]
    assert [d["reason"] for d in oddities.look(song(parts))] == ["crowded_part"]


def xml(lines):
    measures = []
    for count in lines:
        for index in range(count):
            measures.append('<measure number="1">' + ('<print new-system="yes" />' if index == 0 and measures else '') + '</measure>')
    return '<score-partwise><part id="P1">' + "".join(measures) + "</part></score-partwise>"


def merged(measures, doubled):
    """SATB where each measure in `doubled` holds two measures' notes (a barline missed)."""
    return [(name, [note for measure in range(1, measures + 1)
                    for note in notes(measure, measure, midi, per=8 if measure in doubled else 4)])
            for name, midi in (("S", 67), ("A", 62), ("T", 55), ("B", 48))]


def test_a_line_with_far_fewer_measures_than_the_others():
    found = oddities.look(song(merged(8, {1, 2}), measures=8, musicxml=xml([3, 5])))
    assert found == [{"measure": 1, "to": 3, "reason": "uneven_systems"}]
    # A line of long measures, as full of notes as the others (a hymn's verse line), is music.
    assert oddities.look(song(satb(16), measures=16, musicxml=xml([3, 4, 4, 2, 3]))) == []
    # Four against five is music.
    assert oddities.look(song(satb(9), measures=9, musicxml=xml([4, 5]))) == []
    # A short last line, half as wide, is music too.
    report = {"systems": [{"measures": 5, "sung": [{"x0": 0, "x1": 1000}] * 2},
                          {"measures": 2, "sung": [{"x0": 0, "x1": 450}] * 2}]}
    assert oddities.look(song(satb(7), measures=7, musicxml=xml([5, 2])), report) == []
    # A line of one staff is not measured against lines of two.
    report = {"systems": [{"measures": 5, "sung": [{"x0": 0, "x1": 1000}] * 2},
                          {"measures": 2, "sung": [{"x0": 0, "x1": 1000}]}]}
    assert oddities.look(song(satb(7), measures=7, musicxml=xml([5, 2])), report) == []


def test_the_staves_of_a_line_read_with_different_numbers_of_measures():
    report = {"systems": [{"measures": 4, "counts": [4, 4]}, {"measures": 4, "counts": [4, 3]}]}
    assert oddities.look(song(satb()), report) == [{"measure": 5, "to": 8, "reason": "merged_measure"}]


def test_a_last_syllable_that_wants_more():
    melody = notes(1, 8, 67, lyrics=["Glo-", "ri-", "a", None] + [None] * 24 + ["in", "ex-", "cel-", "sis"] + [None] * 0)
    melody[-4]["lyrics"] = {"1": "De-"}
    for note in melody[-3:]:
        note.pop("lyrics", None)
    parts = [("S", melody)] + satb()[1:]
    assert {"measure": 8, "reason": "word_cut"} not in oddities.look(song(parts))  # all in its last measure
    melody = notes(1, 8, 67)
    melody[27]["lyrics"] = {"1": "De-"}  # measure 7, then measure 8 without words
    assert {"measure": 7, "to": 8, "reason": "word_cut"} in oddities.look(song([("S", melody)] + satb()[1:]))
    melody[27]["lyrics"] = {"1": "De"}
    assert oddities.look(song([("S", melody)] + satb()[1:])) == []
