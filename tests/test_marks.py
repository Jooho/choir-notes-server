"""Ties, key changes inside a page, and measures to look at for another reason than their length.

Each rule is tried on a small made-up page written the way the engine writes its file:
a tie it saw is a <tie>, a curve it could not explain is a <slur> on the notehead it was
read at, and every note says where it stands in the picture ("imgpos").

What the app is to do with the fields is in docs/accompaniment-format.md, sections 8 to 10.
"""
import re

from app.convert import (Numbered, curved_rests, key_changes, line_places, mend_ties, musicxml_to_song,
                         shared_numbers, staff_measures)


def _note(token):
    """"C4:2" a note of two quarters, "+E4:2" another note of the same chord, "r:4" a rest.
    Before the name: "~" tied to the note before, ")" a curve the engine could not explain ends here.
    After the length: "~" tied to the next, "(" such a curve begins here, "@350" where it stands."""
    token, _, place = token.partition("@")
    before = re.match(r"[+~)]*", token).group(0)
    after = re.search(r"[~(]*$", token).group(0)
    name, length = token[len(before):len(token) - len(after)].split(":")
    what = "<rest/>" if name == "r" else f"<pitch><step>{name[:-1]}</step><octave>{name[-1]}</octave></pitch>"
    ties = ("<tie type='stop'/>" if "~" in before else "") + ("<tie type='start'/>" if "~" in after else "")
    curves = ("<slur type='stop' number='1'/>" if ")" in before else "") + ("<slur type='start' number='1'/>" if "(" in after else "")
    return (f"<note>{'<chord/>' if '+' in before else ''}{what}<duration>{length}</duration>{ties}<voice>1</voice>"
            f"<notations>{curves}</notations>{f'<!-- imgpos: {place}, 100 -->' if place else ''}</note>")


def _score(tmp_path, name, parts):
    """parts: for every staff its lines of music, each a list of measures, each a string of notes
    (see _note); "k-1" in a measure is a key signature of one flat written there. 4/4."""
    text = "<?xml version='1.0' encoding='utf-8'?><score-partwise version='4.0'><part-list>"
    text += "".join(f"<score-part id='P{i + 1}'><part-name>Voice</part-name></score-part>" for i in range(len(parts)))
    text += "</part-list>"
    for index, lines in enumerate(parts):
        text += f'<part id="P{index + 1}">'
        number = 0
        for line, measures in enumerate(lines):
            for place, measure in enumerate(measures):
                number += 1
                text += f'<measure number="{number}">'
                if line and not place:
                    text += '<print new-system="yes" />'
                if number == 1:
                    text += ("<attributes><divisions>1</divisions><key><fifths>-3</fifths></key>"
                             "<time><beats>4</beats><beat-type>4</beat-type></time>"
                             "<clef><sign>G</sign><line>2</line></clef></attributes>")
                for token in measure.split():
                    if token.startswith("k"):
                        text += f"<attributes><key><fifths>{token[1:]}</fifths></key></attributes>"
                    else:
                        text += _note(token)
                text += "</measure>"
        text += "</part>"
    file = tmp_path / name
    file.write_text(text + "</score-partwise>", encoding="utf-8")
    return str(file)


def _page(tmp_path, sung, right=None, left=None, name="page"):
    path = _score(tmp_path, f"{name}.musicxml", sung)
    piano = _score(tmp_path, f"{name}.piano.musicxml", [right, left]) if right else None
    return musicxml_to_song(path, {"kind": "choir", "slots": len(sung), "systems": []}, None, piano)


def _ties(notes):
    return {(n["measure"], n["beat"], n["midi"]): n["tie"] for n in notes}


# ---------------------------------------------------------------- ties inside a page

def test_a_tied_piano_chord_is_held_on_every_key_it_shares_with_the_next_chord(tmp_path):
    """The engine reads the curve of a tied chord at one notehead only. Seen on real pages:
    the top key was held and the others were struck again."""
    song = _page(tmp_path, sung=[[["C5:4"]]],
                 right=[["G4:2~ +E4:2 +C4:2 ~G4:2 +E4:2 +C4:2"]], left=[["r:4"]])
    assert _ties(song["accompaniment"]["notes"]) == {
        (1, 1.0, 67): "start", (1, 1.0, 64): "start", (1, 1.0, 60): "start",
        (1, 3.0, 67): "stop", (1, 3.0, 64): "stop", (1, 3.0, 60): "stop"}


def test_the_tie_of_a_chord_goes_on_over_a_barline_and_through_a_third_chord(tmp_path):
    song = _page(tmp_path, sung=[[["C5:4", "C5:4"]]],
                 right=[["G4:2~ +E4:2 ~G4:2~ +E4:2", "~G4:4 +E4:4"]], left=[["r:4", "r:4"]])
    assert _ties(song["accompaniment"]["notes"]) == {
        (1, 1.0, 67): "start", (1, 1.0, 64): "start", (1, 3.0, 67): "continue", (1, 3.0, 64): "continue",
        (2, 1.0, 67): "stop", (2, 1.0, 64): "stop"}


def test_keys_that_only_one_of_the_two_chords_has_and_chords_without_a_tie_stay_as_they_are(tmp_path):
    song = _page(tmp_path, sung=[[["C5:4", "C5:4"]]],
                 # G is held while the chord under it changes; then twice the same chord, struck twice.
                 right=[["G4:2~ +E4:2 +C4:2 ~G4:2 +F4:2 +D4:2", "G4:2 +E4:2 G4:2 +E4:2"]], left=[["r:4", "r:4"]])
    ties = _ties(song["accompaniment"]["notes"])
    assert ties[(1, 1.0, 67)] == "start" and ties[(1, 3.0, 67)] == "stop"
    assert all(tie is None for key, tie in ties.items() if key[2] != 67 or key[0] == 2)


def test_a_rest_between_two_chords_breaks_the_tie(tmp_path):
    text = open(_score(tmp_path, "rest.musicxml", [[["G4:1~ +E4:1 r:1 ~G4:2 +E4:2"]]]), encoding="utf-8").read()
    assert mend_ties(text) == text  # nothing reaches over the rest: the file is not touched


def test_a_curve_read_at_another_notehead_of_the_next_chord_is_a_tie(tmp_path):
    """Seen on a real page: F is held into a chord of F and D, the curve's end was read at the D."""
    song = _page(tmp_path, sung=[[["C5:4"]]],
                 right=[["F4:1( F4:1 +)D5:1 E4:1( )G4:1"]], left=[["r:4"]])
    ties = _ties(song["accompaniment"]["notes"])
    assert ties[(1, 1.0, 65)] == "start" and ties[(1, 2.0, 65)] == "stop" and ties[(1, 2.0, 74)] is None
    # A curve from one note to another note is a slur, and is not turned into anything.
    assert ties[(1, 3.0, 64)] is None and ties[(1, 4.0, 67)] is None


def test_two_singers_on_one_stem_each_have_their_own_tie(tmp_path):
    """The chord's tie was given to both singers: the lower one was drawn tied from F to E."""
    song = _page(tmp_path, sung=[[["C5:2~ +F4:2 ~C5:2 +E4:2", "C5:2~ +G4:2 ~C5:2 +G4:2"]]])
    upper, lower = (_ties(part["notes"]) for part in song["parts"])
    assert upper == {(1, 1.0, 72): "start", (1, 3.0, 72): "stop", (2, 1.0, 72): "start", (2, 3.0, 72): "stop"}
    assert lower == {(1, 1.0, 65): None, (1, 3.0, 64): None, (2, 1.0, 67): "start", (2, 3.0, 67): "stop"}


def test_a_file_without_anything_to_mend_is_handed_on_untouched(tmp_path):
    text = open(_score(tmp_path, "plain.musicxml", [[["C4:2~ ~C4:2", "E4:1( F4:1 )G4:2"]]]), encoding="utf-8").read()
    assert mend_ties(text) == text
    assert mend_ties("<score-partwise><part id='P1'><measure number='1'>") == "<score-partwise><part id='P1'><measure number='1'>"


# ---------------------------------------------------------------- ties over the end of a page

def _joined(first, second):
    """The joining rule of docs/accompaniment-format.md, section 9, for one voice: the notes of two
    pages that follow each other, as [(midi, length)] of what sounds."""
    shift = first["measures"][-1]["start"] + first["measures"][-1]["length"]
    notes = [dict(n) for n in first["parts"][0]["notes"]] + [{**n, "onset": n["onset"] + shift} for n in second["parts"][0]["notes"]]
    last, opening = first["parts"][0]["notes"][-1], second["parts"][0]["notes"][0]
    tied = (last["tie"] in ("start", "continue") and opening["tie"] in ("stop", "continue") and last["midi"] == opening["midi"]
            and abs(last["onset"] + last["duration"] - shift) < 1e-6 and opening["onset"] == 0)
    if not tied:  # an open curve that meets nothing was a slur
        last["tie"] = {"start": None, "continue": "stop"}.get(last["tie"], last["tie"])
        notes[len(first["parts"][0]["notes"])]["tie"] = {"stop": None, "continue": "start"}.get(opening["tie"], opening["tie"])
    sounds = []
    for note in notes:
        if note["tie"] in ("stop", "continue") and sounds and sounds[-1][0] == note["midi"]:
            sounds[-1][1] += note["duration"]
        else:
            sounds.append([note["midi"], note["duration"]])
    return [tuple(sound) for sound in sounds]


def test_a_tie_over_the_end_of_the_page_is_kept_open_on_both_pages(tmp_path):
    """Seen on real pages: the last whole note of a page tied to the first of the next was sung twice."""
    first = _page(tmp_path, sung=[[["E4:4", "G4:4("]]], right=[["C4:4", "E4:4( +C4:4"]], left=[["r:4", "C3:4"]], name="one")
    second = _page(tmp_path, sung=[[[")G4:4", "E4:4"]]], right=[[")E4:4 +C4:4", "D4:4"]], left=[["C3:4", "r:4"]], name="two")
    assert [n["tie"] for n in first["parts"][0]["notes"]] == [None, "start"]
    assert [n["tie"] for n in second["parts"][0]["notes"]] == ["stop", None]
    assert _joined(first, second) == [(64, 4.0), (67, 8.0), (64, 4.0)]
    # The piano: the curve was read at one key of the chord; both keys are held, the other hand is not.
    assert _ties(first["accompaniment"]["notes"]) == {(1, 1.0, 60): None, (2, 1.0, 64): "start", (2, 1.0, 60): "start", (2, 1.0, 48): None}
    assert _ties(second["accompaniment"]["notes"]) == {(1, 1.0, 64): "stop", (1, 1.0, 60): "stop", (1, 1.0, 48): None, (2, 1.0, 62): None}


def test_an_open_curve_that_meets_another_note_on_the_next_page_was_a_slur(tmp_path):
    first = _page(tmp_path, sung=[[["E4:4", "G4:4("]]], name="one")
    second = _page(tmp_path, sung=[[[")A4:4", "E4:4"]]], name="two")
    assert _joined(first, second) == [(64, 4.0), (67, 4.0), (69, 4.0), (64, 4.0)]


def test_a_curve_in_the_middle_of_a_page_is_never_an_open_tie(tmp_path):
    song = _page(tmp_path, sung=[[["E4:2( )G4:2", "G4:2( A4:2", "A4:4"]]])
    assert [n["tie"] for n in song["parts"][0]["notes"]] == [None] * 5
    # A tie that ends on the last note and goes on over the page: "continue".
    song = _page(tmp_path, sung=[[["E4:4~", "~E4:4("]]])
    assert [n["tie"] for n in song["parts"][0]["notes"]] == ["start", "continue"]


# ---------------------------------------------------------------- a key change inside the page

def test_a_key_signature_that_changes_inside_the_page_is_said_at_its_measure(tmp_path):
    """Seen on a real page: three flats, then one flat from the second line of music on."""
    song = _page(tmp_path, sung=[[["C5:4", "D5:4"], ["k-1 C5:4", "D5:4"]], [["C4:4", "D4:4"], ["k-1 C4:4", "D4:4"]]])
    assert song["key"] == {"sharps": -3}  # the key the page starts in, as always
    assert song["measures"] == [
        {"number": 1, "start": 0.0, "length": 4.0}, {"number": 2, "start": 4.0, "length": 4.0},
        {"number": 3, "start": 8.0, "length": 4.0, "key": {"sharps": -1}}, {"number": 4, "start": 12.0, "length": 4.0}]


def test_a_key_signature_that_only_one_staff_shows_is_a_misreading(tmp_path):
    song = _page(tmp_path, sung=[[["C5:4", "D5:4"], ["k-2 C5:4", "D5:4"]], [["C4:4", "D4:4"], ["C4:4", "D4:4"]]])
    assert all("key" not in measure for measure in song["measures"])
    # Two staves that show different signatures agree on nothing either.
    song = _page(tmp_path, sung=[[["C5:4", "k-2 D5:4"]], [["C4:4", "k-1 D4:4"]]])
    assert all("key" not in measure for measure in song["measures"])


def test_the_same_key_written_again_is_no_change_and_a_change_back_is_one(tmp_path):
    song = _page(tmp_path, sung=[[["C5:4", "k-3 D5:4", "k-1 E5:4", "k-1 F5:4", "k-3 G5:4"]]])
    assert [(m["number"], m.get("key")) for m in song["measures"]] == [
        (1, None), (2, None), (3, {"sharps": -1}), (4, None), (5, {"sharps": -3})]


def test_a_page_that_is_not_a_choir_page_says_a_key_change_too(tmp_path):
    path = _score(tmp_path, "hymn.musicxml", [[["C5:4", "k-1 D5:4"]], [["C4:4", "k-1 D4:4"]]])
    song = musicxml_to_song(path)
    assert song["key"] == {"sharps": -3}
    assert [m.get("key") for m in song["measures"]] == [None, {"sharps": -1}]
    assert key_changes(open(path, encoding="utf-8").read()) == [{1: -3, 2: -1}, {1: -3, 2: -1}]


def test_one_staff_alone_is_not_believed_about_a_new_signature_at_the_start_of_a_line(tmp_path):
    """A hymn comes from the engine as ONE part. On a photo of one printed in two flats throughout,
    the engine read no flats at the start of the second line and two again at the third: nobody
    is there to say otherwise, and the page was drawn with two key changes it does not have."""
    lines = [["C5:4", "D5:4"], ["k0 C5:4", "D5:4"], ["k-3 C5:4", "D5:4"]]
    path = _score(tmp_path, "hymn.musicxml", [lines])
    song = musicxml_to_song(path)
    assert song["key"] == {"sharps": -3}
    assert all("key" not in measure for measure in song["measures"])
    # The same for a choir page with one sung staff.
    assert all("key" not in measure for measure in _page(tmp_path, sung=[lines])["measures"])
    # A change in the middle of a line is still said, and so is one at a line's start that two staves show.
    path = _score(tmp_path, "hymn.musicxml", [[["C5:4", "D5:4"], ["k0 C5:4", "k-1 D5:4"]]])
    assert [m.get("key") for m in musicxml_to_song(path)["measures"]] == [None, None, None, {"sharps": -1}]
    path = _score(tmp_path, "hymn.musicxml", [lines, lines])
    assert [m.get("key") for m in musicxml_to_song(path)["measures"]] == [None, None, {"sharps": 0}, None, {"sharps": -3}, None]


# ---------------------------------------------------------------- measures to look at

def test_measures_of_a_staff_that_lost_one_are_where_they_stand_in_the_picture():
    # Three measures begin at 200, 600 and 1000; the other staff has only the two on the right.
    assert line_places([[200.0, 600.0, 1000.0], [610.0, 1005.0]]) == [[0, 1, 2], [1, 2]]
    # A barline missed in the middle: one long measure, then the last one where it belongs.
    assert line_places([[200.0, 600.0, 1000.0], [205.0, 995.0]]) == [[0, 1, 2], [0, 2]]
    # A whole-measure rest stands in the middle of its measure: still that measure, not the next.
    assert line_places([[200.0, 600.0, 1000.0], [400.0, 1000.0]]) == [[0, 1, 2], [0, 2]]
    # A first note pushed right a little by an accidental.
    assert line_places([[200.0, 600.0, 1000.0], [200.0, 640.0]]) == [[0, 1, 2], [0, 1]]
    # Places that are not known, or two measures of a staff in one place: counted from the left as before.
    assert line_places([[200.0, 600.0, 1000.0], [None, 1005.0]]) is None
    assert line_places([[200.0, 600.0, 1000.0], [610.0, 620.0]]) is None


def _numbers(*lines):
    result = []
    for line in lines:
        result.append([])
        for number, x in line:
            entry = Numbered(number)
            entry.x = x
            result[-1].append(entry)
    return result


def test_the_common_numbering_follows_the_places_when_they_are_known():
    upper = _numbers([(1, 200.0), (2, 600.0), (3, 1000.0)], [(4, 200.0), (5, 600.0)])
    lower = _numbers([(1, 610.0), (2, 1005.0)], [(3, 200.0), (4, 600.0)])
    maps, starts, odd = shared_numbers([upper, lower])
    assert maps == [{1: 1, 2: 2, 3: 3, 4: 4, 5: 5}, {1: 2, 2: 3, 3: 4, 4: 5}]
    assert starts == [1, 4] and odd == [1]


def test_a_staff_that_lost_its_first_measure_of_a_line_keeps_the_others_in_place(tmp_path):
    """Seen on a real page: in the last line the men's staff was read without its first measure;
    their last note then stood one measure early and the last measure was empty."""
    song = _page(tmp_path, sung=[
        [["E5:4@200", "D5:4@600", "C5:4@1000"]],
        [["C4:4@610", "G3:4@1005"]]])
    assert staff_measures(open(tmp_path / "page.musicxml", encoding="utf-8").read())[1][0][0].x == 610.0
    men = song["parts"][2]["notes"]
    assert [(n["measure"], n["midi"], n["onset"]) for n in men] == [(2, 60, 4.0), (3, 55, 8.0)]
    assert song["doubts"] == [{"measure": 1, "reason": "staves"}]
    # Marked like any other measure to look at, for an app that knows only "problems".
    assert song["problems"] == [{"measure": 1, "expected": 4.0, "actual": 4.0}]


def test_a_first_note_read_as_a_rest_is_marked_when_the_staff_then_moves_with_another(tmp_path):
    """Seen on a real page: words run into the men's first notehead, the engine read a rest."""
    song = _page(tmp_path, sung=[
        [["C5:1 C5:1 B4:1 A4:1", "C5:4"]],
        [["r:1 E4:1 D4:1 C4:1", "C4:4"]]])
    assert song["doubts"] == [{"measure": 1, "reason": "late"}]
    assert song["problems"] == [{"measure": 1, "expected": 4.0, "actual": 4.0}]
    assert [m["length"] for m in song["measures"]] == [4.0, 4.0]


def test_a_voice_that_comes_in_late_in_its_own_rhythm_is_not_marked(tmp_path):
    # One note after a rest (the men answer), another rhythm than the women, or no rest at all.
    song = _page(tmp_path, sung=[
        [["C5:2 C5:2", "C5:1 C5:1 B4:1 A4:1", "C5:1 C5:1 B4:1 A4:1"]],
        [["r:2 E4:2", "r:1 E4:2 C4:1", "E4:1 E4:1 D4:1 C4:1"]]])
    assert "doubts" not in song and song["problems"] == []


def test_a_rest_that_carries_a_curve_was_a_note(tmp_path):
    """Seen on a real page: a whole note with its tie was read as a whole rest with a curve."""
    song = _page(tmp_path, sung=[
        [["C5:4", "C5:4", "C5:4"]],
        [["C4:4", "r:4(", ")C4:4"]]])
    assert curved_rests(open(tmp_path / "page.musicxml", encoding="utf-8").read()) == [set(), {2}]
    assert song["doubts"] == [{"measure": 2, "reason": "rest"}]
    assert {"measure": 2, "expected": 4.0, "actual": 4.0} in song["problems"]


def test_a_measure_with_a_length_problem_keeps_its_own_entry(tmp_path):
    song = _page(tmp_path, sung=[
        [["C5:1 C5:1 B4:1 A4:1 G4:1", "C5:4", "C5:4"]],
        [["r:1 C4:1 E4:1 D4:1 C4:1", "C4:4", "C4:4"]]])
    assert song["problems"] == [{"measure": 1, "expected": 4.0, "actual": 5.0}]
    assert song["doubts"] == [{"measure": 1, "reason": "late"}]
