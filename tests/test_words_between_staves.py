"""Words on a choir page: who sings the row printed between two staves, and which reader reads it.

Every page here is made up: a few measures written the way the engine writes them (each note
with the place of its head), a layout of one system, and words put exactly under the notes.
"""
import json

from app import lyrics
from app.convert import musicxml_to_song
from app.lyrics import _korean_under_the_staves, _mostly_korean, add_lyrics


def _note(length, x, pitch, tie, voice, chord, y):
    what = f"<pitch><step>{pitch[0]}</step><octave>{pitch[1]}</octave></pitch>" if pitch else "<rest />"
    tied = f'<tie type="{tie}" />' if tie else ""
    marks = f'<notations><tied type="{tie}" /></notations>' if tie else "<notations />"
    return (f"<note>{'<chord />' if chord else ''}{what}<duration>{length}</duration>{tied}<voice>{voice}</voice>"
            f"<staff>1</staff>{marks}<!-- imgpos: {int(x)}, {y} --></note>")


def _staff(clef, measures, y):
    """One staff. `measures`: for each measure its voices, each a list of (length in sixteenths,
    x of the head, pitch or None for a rest[, tie]); "C5+C4" is two singers on one stem."""
    out = []
    for number, voices in enumerate(measures, 1):
        inner = ""
        if number == 1:
            inner += (f'<attributes><divisions>4</divisions><clef number="1"><sign>{clef}</sign><line>{2 if clef == "G" else 4}</line>'
                      "</clef><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>")
        for index, voice in enumerate(voices):
            if index:
                inner += "<backup><duration>16</duration></backup>"
            for length, x, pitch, *tie in voice:
                for k, one in enumerate(pitch.split("+") if pitch else [None]):
                    inner += _note(length, x, one, tie[0] if tie else None, index + 1, k > 0, y)
        out.append(f'<measure number="{number}">{inner}</measure>')
    return "".join(out)


def _score(staves):
    """The staves of one system, top to bottom, 200 apart: [(clef, measures)]."""
    parts = "".join(f'<part id="P{i + 1}">{_staff(clef, measures, 130 + 200 * i)}</part>' for i, (clef, measures) in enumerate(staves))
    names = "".join(f'<score-part id="P{i + 1}"><part-name>Voice</part-name></score-part>' for i in range(len(staves)))
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<score-partwise version="4.0"><part-list>{names}</part-list>{parts}</score-partwise>'


def _layout(slots, measures=2):
    """One system: this many sung staves and a piano, each staff 60 high, 200 apart from y = 100."""
    def box(index):
        y = 100.0 + 200 * index
        return {"x0": 200.0, "x1": 1800.0, "top0": y, "bottom0": y + 60, "top1": y, "bottom1": y + 60}
    return {"kind": "choir", "slots": slots, "systems": [
        {"measures": measures, "sung": [{"slot": i, **box(i)} for i in range(slots)], "piano": [box(slots), box(slots + 1)]}]}


def _under(text, x, y=200):
    """A piece of text as a PDF gives it, exactly under its note; y = 200 is between the two sung staves."""
    return {"text": text, "score": 1.0, "left": x - 15, "right": x + 15, "top": y - 20, "bottom": y + 20,
            "y": y, "height": 40, "slope": None, "given": True}


def _read(text, places, y=200):
    """A piece of text as the reader gives it, with the place of each of its letters."""
    return {"text": text, "score": 0.97, "left": places[0] - 15, "right": places[-1] + 15, "top": y - 20, "bottom": y + 20,
            "y": y, "height": 40, "slope": 0.0, "places": list(places)}


def _sing(tmp_path, staves, words, choir=True):
    text = _score(staves)
    path = tmp_path / "page.musicxml"
    path.write_text(text, encoding="utf-8")
    layout = _layout(len(staves), len(staves[0][1])) if choir else None
    return add_lyrics(musicxml_to_song(str(path), layout), text, words, layout)


def _line(song, staff, line, measure):
    part = next(p for p in song["parts"] if p["staff"] == staff and p["line"] == line)
    return [n.get("lyrics", {}).get("1") for n in part["notes"] if n["measure"] == measure]


# Where the four quarter notes of the first and of the second measure stand.
X1, X2 = (260, 350, 440, 530), (660, 750, 840, 930)


def _quarters(xs, pitches):
    return [(4, x, pitch) for x, pitch in zip(xs, pitches)]


WOMEN = [[_quarters(X1, ["C5", "D5", "E5", "F5"])], [_quarters(X2, ["C5", "D5", "E5", "F5"])]]
MEN = [[_quarters(X1, ["C3", "D3", "E3", "F3"])], [_quarters(X2, ["C3", "D3", "E3", "F3"])]]
WORDS = [_under(text, x) for text, x in zip("가나다라마바사아", X1 + X2)]


def test_words_under_a_resting_staff_are_sung_by_the_staff_below(tmp_path):
    # The women rest for the whole first measure; the row between the staves goes on under the men's notes.
    women = [[[(16, 400, None)]], WOMEN[1]]
    song = _sing(tmp_path, [("G", women), ("F", MEN)], WORDS)
    assert _line(song, 1, 0, 1) == list("가나다라")
    # They are not carried over to the women's next notes, and that measure is as it was.
    assert _line(song, 0, 0, 2) == _line(song, 1, 0, 2) == list("마바사아")


def test_words_under_the_rests_of_a_measure_go_to_the_staff_that_has_notes_there(tmp_path):
    # The women come in on the third beat. The men sing all four syllables, the women the last two.
    women = [[[(8, 260, None)] + _quarters(X1[2:], ["E5", "F5"])], WOMEN[1]]
    song = _sing(tmp_path, [("G", women), ("F", MEN)], WORDS)
    assert _line(song, 0, 0, 1) == ["다", "라"]
    assert _line(song, 1, 0, 1) == list("가나다라")


def test_the_lower_singer_gets_the_words_printed_under_their_own_notes(tmp_path):
    # The upper singer holds one note for the measure, the lower one moves in quarters:
    # the syllables under the second to fourth quarter are not piled on the held note.
    both = [[[(16, 260, "G4")], _quarters(X1, ["C4", "D4", "E4", "F4"])],
            [_quarters(X2, ["C5+C4", "D5+D4", "E5+E4", "F5+F4"])]]
    song = _sing(tmp_path, [("G", both), ("F", MEN)], WORDS)
    assert _line(song, 0, 0, 1) == ["가"]
    assert _line(song, 0, 1, 1) == list("가나다라")  # the first is sung by both: they start together
    assert _line(song, 1, 0, 1) == list("가나다라")
    # Where the two singers move together nothing changes: the words are the upper line's.
    assert _line(song, 0, 0, 2) == list("마바사아") and _line(song, 0, 1, 2) == [None] * 4


def test_a_head_seen_in_the_wrong_place_does_not_hand_its_syllable_to_the_other_singer(tmp_path):
    # The engine's place for the upper note of the third chord is 45 off; the beat still stands
    # where the other heads that start on it stand (the lower note and the men's note).
    upper = [(4, 260, "C5"), (4, 350, "D5"), (4, 485, "E5"), (4, 530, "F5")]
    low = [(4, 260, "C4"), (4, 350, "D4"), (4, 440, "E4"), (4, 530, "F4")]
    song = _sing(tmp_path, [("G", [[upper, low], WOMEN[1]]), ("F", MEN)], WORDS)
    assert _line(song, 0, 0, 1) == list("가나다라")
    assert _line(song, 0, 1, 1) == [None] * 4
    assert _line(song, 1, 0, 1) == list("가나다라")


def test_the_staff_below_shares_the_words_note_by_note_where_it_starts_with_the_staff_above(tmp_path):
    # The men hold a half note under the women's first two quarters: three notes for four
    # syllables, and each of them starts together with a note of the women.
    men = [[[(8, 260, "C3")] + _quarters(X1[2:], ["E3", "F3"])], MEN[1]]
    song = _sing(tmp_path, [("G", WOMEN), ("F", men)], WORDS)
    assert _line(song, 0, 0, 1) == list("가나다라")
    assert _line(song, 1, 0, 1) == ["가", "다", "라"]
    # Men who move on their own (an eighth between the women's beats) may sing something else:
    # they get the row only by the count, as before, and here the count does not fit.
    men = [[[(4, 260, "C3"), (2, 350, "D3"), (2, 395, "D3"), (4, 440, "E3"), (4, 530, "F3")]], MEN[1]]
    song = _sing(tmp_path, [("G", WOMEN), ("F", men)], WORDS)
    assert _line(song, 1, 0, 1) == [None] * 5


def test_two_syllables_printed_under_one_note_are_both_sung_on_it(tmp_path):
    # "스도" stands under the second note and the third note is held without a word.
    words = [_under(text, x) for text, x in zip("가스도라", (260, 342, 360, 530))] + WORDS[4:7]
    song = _sing(tmp_path, [("G", WOMEN), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["가", "스 도", None, "라"]
    assert _line(song, 1, 0, 1) == ["가", "스 도", None, "라"]
    # Syllables that each stand under a note of their own stay one to a note.
    assert _line(song, 0, 0, 2) == ["마", "바", "사", None]


def test_a_syllable_under_the_first_of_two_quick_notes_is_sung_there(tmp_path):
    # A quarter, an eighth, two sixteenths, two quarters; "다" stands under the first sixteenth.
    quick = [[[(4, 260, "C5"), (2, 350, "D5"), (1, 395, "E5"), (1, 418, "F5"), (4, 440, "G5"), (4, 530, "F5")]], WOMEN[1]]
    words = [_under(text, x) for text, x in zip("가나다라마", (260, 350, 398, 440, 530))] + WORDS[4:]
    song = _sing(tmp_path, [("G", quick), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["가", "나", "다", None, "라", "마"]


def test_a_note_held_on_a_tie_keeps_its_own_head(tmp_path):
    # A plain page whose words came as text. The same pitch four times, the first two tied: the
    # head of the held note is not the place of the note after it, so "나" is under the third note.
    tied = [[[(4, 260, "C5", "start"), (4, 350, "C5", "stop"), (4, 440, "C5"), (4, 530, "C5")]], WOMEN[1]]
    song = _sing(tmp_path, [("G", tied)], [_under(text, x) for text, x in zip("가나", (260, 440))] + WORDS[4:], choir=False)
    notes = [n for n in song["parts"][0]["notes"] if n["measure"] == 1]
    assert [n.get("lyrics", {}).get("1") for n in notes] == ["가", None, "나", None]


def test_a_mark_the_reader_made_out_of_the_next_letter_is_dropped(tmp_path):
    # "있!" read right before "도다", the mark standing where "도" already is: "있도다" is printed.
    words = [_read("가", [260]), _read("있!", [350, 428]), _read("도다", [440, 530])] + WORDS[4:]
    song = _sing(tmp_path, [("G", WOMEN), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["가", "있", "도", "다"]
    # A mark with room of its own is part of the words.
    words = [_read("가", [260]), _read("있!", [350, 372]), _read("도다", [440, 530])] + WORDS[4:]
    song = _sing(tmp_path, [("G", WOMEN), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["가", "있!", "도", "다"]


def test_one_syllable_read_twice_in_the_same_place_is_one_syllable(tmp_path):
    # The reader sometimes gives two syllables for one printed one; they stand closer together
    # than two printed syllables can (here 8 apart, the letters being 40 high).
    words = [_read("가나등다", [260, 350, 358, 440])] + WORDS[4:]
    song = _sing(tmp_path, [("G", WOMEN), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["가", "나", "다", None]


def _item(text, left, right, y, score=0.95):
    return {"text": text, "score": score, "left": left, "right": right, "top": y - 15, "bottom": y + 15,
            "y": y, "height": 30.0, "slope": 0.0}


# The first page of a piece as the Korean reader sees it: title in two languages, the writers,
# chord names over the piano and the publisher's lines in Latin letters; the words under the staves.
_AROUND = [_item("Living Hope", 800, 1200, 40), _item("Words and Music by Somebody Someone and Another Person", 900, 1800, 70),
           _item("Arranged by Yet Another Person", 1300, 1800, 90), _item("Bb F/A Gm7 Eb Bb/D Cm7 F Bb", 250, 1700, 470),
           _item("Copyright 2017 Some Publishing Company and Another Music Publisher", 300, 1700, 960),
           _item("All rights reserved. Used by permission. International copyright secured.", 300, 1700, 990),
           _item("o b o d o b p q o", 300, 900, 600, score=0.8)]
_KOREAN_ROWS = [_item("주 예수 나의 산 소망", 300, 900, 200), _item("그 이름 찬양해", 1000, 1500, 200)]
_ENGLISH_ROWS = [_item("How great the chasm that lay between us", 300, 1500, 200),
                 _item("How high the mountain I could not climb", 300, 1500, 400)]


def test_the_words_under_the_sung_staves_say_whether_a_choir_page_is_korean():
    layout = _layout(2)
    page = _AROUND + _KOREAN_ROWS
    # Counted over the whole page the Latin letters win by far...
    assert _mostly_korean(page, crowded=True) is False
    # ...but what is sung is Korean.
    assert _korean_under_the_staves(page, layout) is True
    # A page sung in English stays with the usual reader: a Korean title above the music, and
    # a few Korean signs the Korean reader makes out of notes and English words, do not count.
    title = _item("주 예수 나의 산 소망", 700, 1300, 20)
    stray = [_item("이", 400, 430, 200, score=0.6), _item("으 드", 700, 760, 400, score=0.7), _item("오", 900, 930, 200, score=0.92)]
    assert _korean_under_the_staves(_AROUND + [title] + _ENGLISH_ROWS + stray, layout) is False
    # Both languages under the staves, the English row the longer one: the page keeps its reader.
    assert _korean_under_the_staves(_AROUND + _ENGLISH_ROWS + [_item("주 예수 나의 산", 300, 800, 230)], layout) is False
    # Too little to go by, or nobody noted where the staves are.
    assert _korean_under_the_staves(_AROUND + [_item("주 예수", 300, 500, 200)], layout) is False
    assert _korean_under_the_staves(page, None) is False
    assert _korean_under_the_staves(page, {"kind": "choir", "slots": 0, "systems": []}) is False


def test_a_choir_page_with_much_latin_text_around_korean_words_is_read_by_the_korean_reader(monkeypatch, tmp_path):
    import cv2
    import numpy

    photo = tmp_path / "photo.jpg"
    cv2.imwrite(str(photo), numpy.full((1000, 2000, 3), 255, numpy.uint8))

    class Result:
        def __init__(self, items):
            self.boxes = [[(i["left"], i["top"]), (i["right"], i["top"]), (i["right"], i["bottom"]), (i["left"], i["bottom"])] for i in items]
            self.txts = [i["text"] for i in items]
            self.scores = [i["score"] for i in items]

    monkeypatch.setattr(lyrics, "_korean_reader", lambda picture: Result(_AROUND + _KOREAN_ROWS))
    monkeypatch.setattr(lyrics, "_last_look", {})
    # Nothing was noted about the staves: the page keeps the words it has, as before.
    assert lyrics.read_korean_text(str(photo)) is None
    # With the engine's note of where the staves are, beside the picture, the Korean words are found.
    photo.with_suffix(".layout.json").write_text(json.dumps(_layout(2)), encoding="utf-8")
    monkeypatch.setattr(lyrics, "_last_look", {})
    words = lyrics.read_korean_text(str(photo))
    assert words and any("산 소망" in item["text"] for item in words)
    # A page sung in English is left alone, staves noted or not.
    monkeypatch.setattr(lyrics, "_korean_reader", lambda picture: Result(_AROUND + _ENGLISH_ROWS))
    monkeypatch.setattr(lyrics, "_last_look", {})
    assert lyrics.read_korean_text(str(photo)) is None


# --- Found by reading more real pieces with the rules above (Dec 2026); every page here is made up. ---

def test_men_with_as_many_notes_as_syllables_sing_them_in_order_whatever_the_rhythm_above(tmp_path):
    # The women sing a dotted figure (the third note comes half a beat late), the men four even
    # quarters: each of the men's notes starts with some note above, yet not with the third syllable.
    women = [[[(4, 260, "C5"), (6, 350, "D5"), (2, 485, "E5"), (4, 530, "F5")], _quarters(X1, ["C4", "D4", "E4", "F4"])], WOMEN[1]]
    words = [_under(text, x) for text, x in zip("가나다라", (260, 350, 485, 530))] + WORDS[4:]
    song = _sing(tmp_path, [("G", women), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == list("가나다라")
    assert _line(song, 1, 0, 1) == list("가나다라")


def test_men_who_move_with_the_alto_sing_the_altos_own_row(tmp_path):
    # The soprano holds "가" for three beats and sings "라"; the alto has a row of her own under
    # it ("하 나 두 리"), and the men move with the alto.
    women = [[[(12, 260, "G5"), (4, 530, "F5")], _quarters(X1, ["C4", "D4", "E4", "F4"])], WOMEN[1]]
    words = [_under("가", 260), _under("라", 530)] + [_under(text, x, 240) for text, x in zip("하나두리", X1)] + WORDS[4:]
    song = _sing(tmp_path, [("G", women), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["가", "라"]
    assert _line(song, 0, 1, 1) == list("하나두리")
    assert _line(song, 1, 0, 1) == list("하나두리")


def test_a_row_that_lost_syllables_to_another_singer_is_not_hung_by_counting(tmp_path):
    # Measure 1: the women come in on the third beat (the first two syllables are the men's).
    # Measure 2: "스도" under the second of three notes. What is left for the women is five
    # syllables for five notes, but they are not one to a note.
    women = [[[(8, 260, None)] + _quarters(X1[2:], ["E5", "F5"])], [[(4, 660, "C5"), (4, 750, "D5"), (8, 840, "E5")]]]
    words = WORDS[:4] + [_under(text, x) for text, x in zip("마스도", (660, 742, 760))]
    song = _sing(tmp_path, [("G", women), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["다", "라"]
    assert _line(song, 0, 0, 2) == ["마", "스 도", None]


def test_staves_whose_rhythm_was_read_differently_keep_their_own_heads(tmp_path):
    # Both staves rest on the first beat and sing three quarters. The engine read the men's rest
    # at the end of the measure instead: their notes carry beats 1 2 3, the women's 2 3 4.
    women = [[[(4, 260, None)] + _quarters(X1[1:], ["D5", "E5", "F5"])], WOMEN[1]]
    men = [[_quarters(X1[1:], ["D3", "E3", "F3"]) + [(4, 560, None)]], MEN[1]]
    words = [_under(text, x) for text, x in zip("나다라", X1[1:])] + WORDS[4:]
    song = _sing(tmp_path, [("G", women), ("F", men)], words)
    assert _line(song, 0, 0, 1) == list("나다라")
    assert _line(song, 1, 0, 1) == list("나다라")


def test_heads_of_another_staff_seen_far_off_do_not_move_a_note_whose_own_staff_agrees(tmp_path):
    # Two eighths on the first beat, the syllable under the first. Soprano and alto heads agree;
    # the men's heads of that beat were seen 45 and 55 to the left.
    upper = [(2, 260, "C5"), (2, 305, "D5"), (4, 350, "E5"), (4, 440, "F5"), (4, 530, "G5")]
    low = [(2, 260, "A4"), (2, 305, "B4"), (4, 350, "C5"), (4, 440, "D5"), (4, 530, "E5")]
    men = [[_quarters((215, 350, 440, 530), ["C4", "D4", "E4", "F4"]), _quarters((205, 350, 440, 530), ["C3", "D3", "E3", "F3"])], MEN[1]]
    words = [_under(text, x) for text, x in zip("가나다라", (278, 350, 440, 530))] + WORDS[4:]
    song = _sing(tmp_path, [("G", [[upper, low], WOMEN[1]]), ("F", men)], words)
    assert _line(song, 0, 0, 1) == ["가", None, "나", "다", "라"]


def test_syllables_printed_apart_are_one_to_a_note_however_far_off_the_heads_were_seen(tmp_path):
    # Four quarters, four syllables with room between them; the first two heads were seen 68 and 63 to the left.
    # (The next measure has a note more than syllables, so the line cannot simply be counted out.)
    women = [[_quarters((192, 287, 433, 517), ["C5", "D5", "E5", "F5"])],
             [[(2, 660, "C5"), (2, 705, "B4")] + _quarters(X2[1:], ["D5", "E5", "F5"])]]
    men = [[[(16, 400, None)]], MEN[1]]
    song = _sing(tmp_path, [("G", women), ("F", men)], WORDS)
    assert _line(song, 0, 0, 1) == list("가나다라")
    assert _line(song, 0, 0, 2) == ["마", None, "바", "사", "아"]


def test_a_long_syllable_printed_from_its_held_note_on_stays_with_that_note(tmp_path):
    # Words in Latin letters as text of the page: "through" is held for three beats and printed
    # from its note on to the right, as notation programs do, so its middle stands under the
    # alto's moving eighths.
    def text(word, left, right):
        return {**_under(word, 0), "left": left, "right": right}
    upper = [(12, 260, "C5"), (4, 530, "F5")]
    low = [(2, 260 + 45 * k, pitch) for k, pitch in enumerate(["C4", "D4", "E4", "F4", "E4", "D4", "C4", "D4"])]
    words = [text("through", 248, 348), text("night", 505, 555)] + [text("la", x - 15, x + 15) for x in X2]
    song = _sing(tmp_path, [("G", [[upper, low], WOMEN[1]]), ("F", MEN)], words)
    assert _line(song, 0, 0, 1) == ["through", "night"]
    assert _line(song, 0, 1, 1) == [None] * 8


def test_narrow_print_is_not_taken_for_syllables_read_twice():
    # Condensed letters: syllables stand a little under half the line's height apart, and the
    # reader's places for them waver by a few pixels.
    places = [100, 128, 154, 184, 210, 240, 266]
    tokens = lyrics._tokens("거룩하신하나님", 85, 281, places, 60)
    assert [t["text"] for t in tokens] == list("거룩하신하나님")
    # One sign read as two is still one, in a line that shows its own spacing and in a lone pair.
    assert [t["text"] for t in lyrics._tokens("거룩뚫등하신", 85, 255, [100, 128, 156, 165, 184, 212], 60)] == list("거룩뚫하신")
    assert [t["text"] for t in lyrics._tokens("뚫등", 85, 135, [100, 117], 52)] == ["뚫"]


def test_the_upper_singer_keeps_the_word_the_lower_one_comes_in_with_later(tmp_path):
    # The men have a row of their own. The tenor starts on the first beat, the bass comes in on
    # the second, and the syllable is printed under the bass's entry; then both go on together.
    women = [[[(16, 400, None)]], WOMEN[1]]
    tenor = [(8, 260, "C4"), (4, 440, "E4"), (4, 530, "F4")]
    bass = [(4, 260, None), (4, 350, "D3"), (4, 440, "E3"), (4, 530, "F3")]
    words = [_under(text, x, 400) for text, x in zip("가나다", X1[1:])] + WORDS[4:]
    song = _sing(tmp_path, [("G", women), ("F", [[tenor, bass], MEN[1]])], words)
    assert _line(song, 1, 0, 1) == list("가나다")
    assert _line(song, 1, 1, 1) == list("가나다")
    # A tenor who only holds a note while the bass sings an echo under it gets none of the echo.
    tenor, bass = [(16, 260, "C4")], _quarters(X1, ["C3", "D3", "E3", "F3"])
    song = _sing(tmp_path, [("G", women), ("F", [[tenor, bass], MEN[1]])], words)
    assert _line(song, 1, 0, 1) == [None]
    assert _line(song, 1, 1, 1) == [None] + list("가나다")


def test_a_roughly_placed_word_on_a_choir_page_does_not_start_on_a_quick_note_after_a_longer_one(tmp_path):
    # A read line without letter places (here several syllables read as one word): its middle
    # happens to stand at the sixteenth that only carries the first syllable on.
    women = [[[(3, 260, "C5"), (1, 327, "D5"), (4, 350, "E5"), (4, 440, "F5"), (4, 530, "G5")]], WOMEN[1]]
    read = {"text": "lala", "score": 0.97, "left": 290, "right": 350, "top": 180, "bottom": 220, "y": 200, "height": 40, "slope": 0.0}
    words = [read] + [_under(text, x) for text, x in zip(["do", "re", "mi", "fa"], X2)]
    song = _sing(tmp_path, [("G", women), ("F", MEN)], words)
    assert _line(song, 0, 0, 1)[1] is None
    assert "lala" in _line(song, 0, 0, 1)
