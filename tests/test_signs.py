"""The signs that say in what order a song is sung, found on a made-up page (app/signs.py)."""
from app.signs import find_signs, read_text


def _measure(number, things):
    """A measure of the engine's file: "n300" a note at x 300, "r420" a rest, "|:" and ":|" repeat signs."""
    body = ""
    for thing in things.split():
        if thing == "|:":
            body += '<barline location="right"><repeat direction="forward" /></barline>'
        elif thing == ":|":
            body += '<barline location="right"><repeat direction="backward" /></barline>'
        elif thing == "[":
            body += '<barline location="left"><ending type="start" number="1" /></barline>'
        else:
            what = "<rest />" if thing[0] == "r" else "<pitch><step>A</step><octave>4</octave></pitch>"
            body += f"<note>{what}<duration>4</duration><!-- imgpos: {thing[1:].split('@')[0]}, {thing.split('@')[1]} --></note>"
    return f'<measure number="{number}">{body}</measure>'


def _page(*measures):
    return "<score-partwise><part id='P1'>" + "".join(_measure(n + 1, m) for n, m in enumerate(measures)) + "</part></score-partwise>"


STAFF_1 = {"x0": 100, "x1": 1300, "top0": 300, "top1": 300, "bottom0": 350, "bottom1": 350}
STAFF_2 = {"x0": 100, "x1": 1300, "top0": 700, "top1": 700, "bottom0": 750, "bottom1": 750}


def _word(text, left, top, wide=60):
    return {"text": text, "left": left, "right": left + wide, "top": top, "bottom": top + 30, "score": 0.99}


def test_what_a_line_says_about_the_order():
    assert read_text("2") == [{"kind": "ending", "times": [2]}]
    assert read_text("1-4 to Verses") == [{"kind": "ending", "times": [1, 2, 3, 4]}, {"kind": "to", "to": "verses"}]
    assert read_text("1, 2") == [{"kind": "ending", "times": [1, 2]}]
    assert read_text("to Verses/") == [{"kind": "to", "to": "verses"}]
    assert read_text("(Final time)") == [{"kind": "ending", "final": True}]
    assert read_text("Fine") == [{"kind": "fine"}] and read_text("Fin") == [{"kind": "fine"}]
    assert read_text("D.C. al Fine") == [{"kind": "dc", "al": "fine"}]
    assert read_text("D.C./al%") == [{"kind": "dc"}]
    assert read_text("D.S. al Coda") == [{"kind": "ds", "al": "coda"}]
    assert read_text("Refrain/Estribillo (q = ca. 72)") == [{"kind": "refrain"}]
    assert read_text("Verse 3: Cantor/Choir") == [{"kind": "verses", "verse": 3}]
    for words in ("1. Oh, the sweet - ness", "Tenor", "rit.", "Finally we sing", "Do not fear", "To God be glory", "D.C. always"):
        assert read_text(words) == [], words


def test_a_refrain_with_two_endings_a_last_one_and_verses():
    # Line 1: the refrain, repeated. Line 2: its last measure, then ending 1 (its "1" was not read),
    # ending 2 "to Verses", the ending "Final" and a measure of rest marked "Fine". Line 3: the verses.
    page = _page("|: r150@320 n300@320 n500@320", "n700@320 n1200@320",
                 "n150@720 n300@720", "n400@720 r460@720 :|", "n560@720 r640@720", "n760@720 r840@720", "r1000@720")
    words = [_word("Refrain (q = 72)", 120, 215, 300), _word("2", 530, 625, 20), _word("to Verses/", 570, 640, 90),
             _word("Final", 730, 622), _word("Fine", 1040, 650), _word("Tenor", 110, 560),
             _word("Ho - ly Spir - it", 200, 420, 400), _word("1.", 1250, 250, 25)]
    signs = find_signs(page, words, [STAFF_1, STAFF_2])
    assert signs == [
        {"measure": 1, "kind": "refrain"},
        {"measure": 1, "kind": "repeat-start"},
        {"measure": 4, "kind": "ending", "times": [1], "guessed": True},
        {"measure": 4, "kind": "repeat-end"},
        {"measure": 5, "kind": "ending", "times": [2]},
        {"measure": 5, "kind": "to", "to": "verses"},
        {"measure": 6, "kind": "ending", "final": True},
        {"measure": 7, "kind": "fine"},
    ]


def test_a_bare_figure_over_a_staff_is_no_ending_without_a_repeat_sign():
    page = _page("n150@320 n500@320", "n700@320 n1200@320")
    assert find_signs(page, [_word("2", 680, 230, 20), _word("3", 400, 240, 20)], [STAFF_1]) == []
    # "D.C." at the end of the line belongs to its last measure, wherever on the line it is read.
    assert find_signs(page, [_word("D.C.", 1150, 240)], [STAFF_1]) == [{"measure": 2, "kind": "dc"}]
    # Words far above the staff (the line of music before) and beside it are not looked at.
    assert find_signs(page, [_word("Fine", 600, 100), _word("Fine", 1500, 250)], [STAFF_1]) == []


def test_a_first_ending_that_was_read_is_not_guessed_again():
    page = _page("|: n150@320 n300@320", "n400@320 :|", "n700@320")
    signs = find_signs(page, [_word("1.", 370, 240, 25), _word("2.", 660, 240, 25)], [STAFF_1])
    assert [s for s in signs if s["kind"] == "ending"] == [{"measure": 2, "kind": "ending", "times": [1]},
                                                          {"measure": 3, "kind": "ending", "times": [2]}]


def test_to_verses_at_the_far_end_of_a_bracket_stays_with_its_ending():
    # "1-4 ... to Verses | Final ... Fine": the first of the two measures holds one long note at its left,
    # so "to Verses" at its right end looks as if it stood over the next one.
    page = _page("n150@320 n300@320", "n400@320", "n700@320", "n1000@320")
    words = [_word("1-4", 370, 240, 40), _word("to Verses", 560, 250, 90), _word("Final", 660, 240), _word("Fine", 1080, 250)]
    assert find_signs(page, words, [STAFF_1]) == [
        {"measure": 2, "kind": "ending", "times": [1, 2, 3, 4]}, {"measure": 2, "kind": "to", "to": "verses"},
        {"measure": 3, "kind": "ending", "final": True}, {"measure": 4, "kind": "fine"}]
    # A second staff of the same line shows how wide the measure is: found there without the rule above.
    lower = {**STAFF_1, "top0": 500, "top1": 500, "bottom0": 550, "bottom1": 550}
    both = page.replace("</part>", "</part><part id='P2'>" + "".join(
        _measure(n + 1, m) for n, m in enumerate(["n150@520", "n400@520 n480@520 n560@520 n630@520", "n700@520", "n1000@520"])) + "</part>")
    found = find_signs(both, [_word("to Verses", 560, 250, 90), _word("2", 370, 240, 20), _word("3", 660, 240, 20)], [[STAFF_1, lower]])
    assert {"measure": 2, "kind": "to", "to": "verses"} in found


def test_a_heading_for_several_verses_names_them_all():
    assert read_text("Verses 1, 2: Cantor") == [{"kind": "verses", "verse": 1, "verses": [1, 2]}]
    assert read_text("Verses 3-5:") == [{"kind": "verses", "verse": 3, "verses": [3, 4, 5]}]
    assert read_text("Verse 3: Cantor/Choir") == [{"kind": "verses", "verse": 3}]
    assert read_text("Verses: Cantor/Choir") == [{"kind": "verses"}]
    # Other verses for another day, under a long heading: no sign (what follows "D.C. al Fine" is not sung).
    assert read_text("Alternate Verses for the Easter Vigil: Cantor/Choir") == []


def test_a_first_ending_closed_by_dc_is_guessed_when_its_figure_was_not_read():
    # Ending 1 (measure 2) goes back with "D.C."; its "1" was not read. Ending "2-5 to Verses", then "Final".
    page = _page("n150@320 n300@320", "n400@320 n500@320", "n700@320 n800@320", "n1000@320 n1200@320")
    words = [_word("D.C.", 520, 250), _word("2-5", 690, 230, 40), _word("to Verses", 760, 250, 90), _word("Final", 990, 232)]
    signs = find_signs(page, words, [STAFF_1])
    assert {"measure": 2, "kind": "ending", "times": [1], "guessed": True} in signs
    assert {"measure": 3, "kind": "ending", "times": [2, 3, 4, 5]} in signs


def test_a_short_measure_at_the_edge_of_a_part_of_the_song_is_no_wrong_length():
    from app.signs import without_section_edges
    signs = [{"measure": 4, "kind": "ending", "times": [1, 2]}, {"measure": 6, "kind": "ending", "final": True},
             {"measure": 7, "kind": "fine"}, {"measure": 8, "kind": "verses"}, {"measure": 14, "kind": "ds"}]
    problems = [{"measure": 8, "expected": 4.0, "actual": 1.0},   # the verse's upbeat
                {"measure": 10, "expected": 4.0, "actual": 2.0},  # in the middle of the verse: stays
                {"measure": 14, "expected": 4.0, "actual": 3.0},  # the measure before D.S., short by the upbeat
                {"measure": 7, "expected": 4.0, "actual": 5.0}]   # too much is a finding wherever it stands
    assert [p["measure"] for p in without_section_edges(problems, signs)] == [10, 7]
    assert without_section_edges(problems, []) == problems


def test_a_short_measure_every_singer_fills_alike_is_another_time_not_a_finding():
    from app.signs import without_agreed_lengths

    def part(name, notes):
        return {"id": name, "notes": [{"measure": m, "beat": b, "duration": d} for m, b, d in notes]}

    problems = [{"measure": 10, "expected": 4.0, "actual": 2.0}, {"measure": 12, "expected": 4.0, "actual": 3.0},
                {"measure": 14, "expected": 4.0, "actual": 5.0}]
    parts = [part("S", [(10, 1, 1), (10, 2, 1), (12, 1, 2), (12, 3, 1)]), part("A", [(10, 1, 1), (10, 2, 1), (12, 1, 3)]),
             part("T", [(10, 1, 2), (12, 1, 2)]), part("B", [(10, 1, 2), (12, 1, 3)])]
    # Measure 10: two beats for all four. Measure 12: the tenor has a hole. Measure 14: too much.
    assert [p["measure"] for p in without_agreed_lengths(problems, parts)] == [12, 14]
    # Two singers alone are too few to go by.
    assert len(without_agreed_lengths(problems[:1], parts[:2])) == 1
