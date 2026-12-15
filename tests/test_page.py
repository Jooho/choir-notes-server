"""A photographed hymnal page: what of it is the song, which staves are sung together, the key and
time of the page, and the headings of the songs on it (POST /layout). See app/page.py.

Everything here is made up: staves as plain numbers, pages as small drawings, scores as small files
written the way the engine writes them. No photo of a real hymnal is kept in the project."""
import importlib

import cv2
import numpy as np
import pytest

from app import page
from app.convert import musicxml_to_song, settle_keys, without_copies


# ---------------------------------------------------------------- the page itself

def test_the_back_of_the_page_showing_through_is_no_staff():
    # Darkness of the lines over the paper: real staves around 0.4, two staves from the back near 0.95.
    assert page.ghosts([0.53, 0.43, 0.95, 0.35, 0.95, 0.3]) == [False, False, True, False, True, False]
    # A dim, blurred photo: every staff is light, none is the back of the page.
    assert page.ghosts([0.81, 0.8, 0.66, 0.63, 0.58]) == [False] * 5
    assert page.ghosts([0.97, 0.45]) == [True, False]
    assert page.ghosts([0.95]) == [False]  # one staff alone is never thrown away


def test_slices_of_the_neighbouring_page_are_no_staves_of_this_page():
    width = 2000
    staves = [{"x0": 300, "x1": 1700, "y": 500}, {"x0": 310, "x1": 1710, "y": 900}, {"x0": 300, "x1": 1700, "y": 1300},
              {"x0": -10, "x1": 1700, "y": 1700}]  # the engine ran this one on into the page before
    column = page.main_column(staves)
    left, right = page.column_at(column, 1000)
    assert abs(left - 300) < 5 and abs(right - 1700) < 5
    assert page.off_page({"x0": 1780, "x1": 1995, "y": 800}, column, width)  # the next page, at the right edge
    assert page.off_page({"x0": 0, "x1": 250, "y": 800}, column, width)  # the page before, at the left edge
    assert page.off_page({"x0": 0, "x1": 380, "y": 800}, column, width)  # mostly beside the column
    assert not page.off_page({"x0": 300, "x1": 900, "y": 800}, column, width)  # a short last line of this page
    assert not page.off_page({"x0": 300, "x1": 1700, "y": 800}, column, width)
    # A staff the engine ran on into the neighbouring page is cut back to the column (with room for a brace).
    low, high = page.kept_range(column, 16, 1700)
    assert 150 < low < 300 and 1700 < high < 1780
    assert page.main_column([{"x0": 300, "x1": 1700, "y": 0}]) is None


def test_a_page_photographed_at_an_angle_keeps_its_longer_lower_staves():
    # Seen on a gallery photo: the staves end 90 pixels further right at the bottom than at the top.
    staves = [{"x0": 270 + 5 * i, "x1": 1720 + 11 * i, "y": 300 + 300 * i} for i in range(9)]
    column = page.main_column(staves)
    for box in staves:
        low, high = page.kept_range(column, 16, box["y"])
        assert low < box["x0"] and box["x1"] < high


def test_the_page_ends_where_the_paper_turns_darker():
    # The table, the page, the neighbouring page curving away in shadow.
    profile = [30.0] * 40 + [220.0] * 400 + [228.0] * 100 + [190.0] * 60
    left, right = page.page_bounds(profile)
    assert 35 <= left <= 45 and 535 <= right <= 545
    # A page lit unevenly from one side is still one page.
    even = [150.0 + 60.0 * i / 500 for i in range(500)]
    assert page.page_bounds(even) == (0, 500)


def _staff_picture():
    """A white picture with one staff of five lines (y 100..140), two barlines, a stem and a note's beam."""
    ink = np.zeros((260, 600), dtype=bool)
    for y in (100, 110, 120, 130, 140):
        ink[y, 20:580] = True
    ink[100:141, 200] = True  # a barline
    ink[100:141, 401] = True  # another
    ink[85:136, 300] = True  # a stem running on above the staff
    ink[112:141, 350] = True  # a short stem
    return ink


def test_barlines_are_found_and_stems_are_not():
    ink = _staff_picture()
    xs = np.arange(20, 580)
    found = page.barlines(ink, np.full(len(xs), 100.0), np.full(len(xs), 140.0), xs, 10.0)
    assert [round(x) for x in found] == [200, 401]


def test_staves_sung_together_have_their_barlines_in_the_same_places():
    assert page.aligned([300, 700, 1100, 1500], [302, 698, 1103, 1499], 16)
    assert not page.aligned([300, 700, 1100, 1500], [450, 900, 1300, 1500], 16)
    # The lines at the start and the end of every line of music say nothing.
    assert not page.aligned([100, 600, 1500], [100, 900, 1500], 16, start=100, end=1500)
    assert not page.aligned([700], [700], 16)


# ---------------------------------------------------------------- names beside the staves

def test_names_printed_beside_staves():
    assert page.label_kind("Descant (Verse 2 only)") == "descant"
    assert page.label_kind("Melody") == "melody"
    assert page.label_kind("Harmony") == "harmony"
    assert page.label_kind("Soprano") == page.label_kind("Alto") == "upper"
    assert page.label_kind("Tenor") == page.label_kind("Bass") == "lower"
    assert page.label_kind("*Refrain") == "refrain"
    assert page.label_kind("Verses: Unison") == "verses"
    for text in ("alt - ed.", "Bassoon", "and my spir - it", "Hur-ry, the Lord", ""):
        assert page.label_kind(text) is None


def test_a_name_belongs_to_the_staff_next_to_it():
    staves = [{"x0": 300, "x1": 1900, "top": 1000, "bottom": 1100},
              {"x0": 300, "x1": 1900, "top": 1300, "bottom": 1400}]
    words = [
        {"text": "Descant (Verse 2 only)", "left": 290, "right": 700, "top": 930, "bottom": 990},
        {"text": "Melody", "left": 290, "right": 420, "top": 1240, "bottom": 1300},
        {"text": "Is - ra - el", "left": 1500, "right": 1800, "top": 1130, "bottom": 1180},
        {"text": "Alto", "left": 0, "right": 90, "top": 1400, "bottom": 1450},  # far left: the neighbouring page
    ]
    assert page.labels_of(staves, words) == [["descant"], ["melody"]]


# ---------------------------------------------------------------- systems and sung staves

def _staff(joined=False, aligned=False, labels=()):
    return {"joined": joined, "aligned": aligned, "labels": list(labels)}


def test_verses_on_one_staff_then_a_descant_over_the_melody():
    # Four lines of the melody, then "Descant" over "Melody" joined at the left.
    plan = page.plan([_staff(labels=["verses"]), _staff(), _staff(), _staff(),
                      _staff(joined=True, labels=["descant"]), _staff(labels=["melody"])])
    assert [s["sung"] for s in plan["systems"]] == [[0], [1], [2], [3], [5]]
    assert plan["slots"] == 1 and plan["voices"] == "melody" and plan["descant"]


def test_a_refrain_with_a_descant_over_the_choir_and_one_without_names():
    # A descant over the melody; then twice a descant over soprano-alto and tenor-bass (bracketed),
    # the names printed at the first of them only.
    plan = page.plan([
        _staff(joined=True), _staff(),
        _staff(joined=True, labels=["descant", "refrain"]), _staff(joined=True, labels=["upper", "upper"]),
        _staff(labels=["lower", "lower"]),
        _staff(aligned=True), _staff(joined=True), _staff(),
    ])
    assert [s["staves"] for s in plan["systems"]] == [[0, 1], [2, 3, 4], [5, 6, 7]]
    assert [s["sung"] for s in plan["systems"]] == [[0, 1], [3, 4], [6, 7]]
    assert plan["voices"] == "choir" and plan["slots"] == 2 and plan["descant"] and not plan["uniform"]


def test_a_lone_staff_above_the_choirs_bracket_is_a_descant():
    plan = page.plan([_staff(aligned=True), _staff(joined=True), _staff()])
    assert plan["systems"][0]["sung"] == [1, 2] and plan["descant"]


def test_melody_and_harmony_without_a_brace_are_sung_together():
    plan = page.plan([
        _staff(aligned=True, labels=["refrain", "melody"]), _staff(labels=["harmony"]),
        _staff(aligned=True), _staff(),
        _staff(joined=True, labels=["verses"]), _staff(),
        _staff(),
    ])
    assert [s["sung"] for s in plan["systems"]] == [[0, 1], [2, 3], [4, 5], [6]]
    assert plan["voices"] == "parts" and plan["slots"] == 2
    assert plan["systems"][1]["roles"] == {2: "melody", 3: "harmony"}  # the names hold for the systems after


def test_which_voice_a_staff_of_a_smaller_system_is():
    assert page.slot_places({"sung": [5], "roles": {}}, 2, [False]) == [0]  # the melody: soprano
    assert page.slot_places({"sung": [5], "roles": {}}, 2, [True]) == [1]  # a bass staff alone
    assert page.slot_places({"sung": [5], "roles": {5: "harmony"}}, 2, [False]) == [1]
    assert page.slot_places({"sung": [5, 6], "roles": {}}, 2, [False, True]) == [0, 1]
    assert page.slot_places({"sung": [5, 6], "roles": {}}, 3, [False, True]) == [0, 2]


# ---------------------------------------------------------------- headings, for POST /layout

def _line(text, top, height, left, right):
    return {"text": text, "left": left, "right": right, "top": top, "bottom": top + height, "height": height, "score": 0.99}


def test_two_songs_on_one_page():
    items = [
        _line("ADVENT & CHRISTMAS", 620, 56, 210, 650),
        _line("231—ALLELUIA! HURRY, THE LORD IS NEAR, cont. (2)", 660, 54, 985, 1940),
        _line("1. save", 920, 52, 240, 410), _line("2. smooth", 966, 52, 240, 440),
        _line("4. Prince", 1076, 52, 240, 435), _line("Hur - ry, the Lord", 1008, 54, 908, 1345),
        _line("Published by OCP. All rights reserved.", 1256, 52, 250, 830),
        _line("ADVENT LAMB OF GOD", 1407, 70, 800, 1387), _line("232", 1409, 82, 1812, 1958),
        _line("Gently (= ca. 52)", 1522, 54, 221, 572), _line("1.2", 1540, 50, 1636, 1720),
        _line("Lamb of God, you take a- way the", 1799, 54, 412, 1228), _line("8", 2314, 51, 1035, 1076),
        _line("All rights reserved. Exclusive agent: OCP.", 3482, 60, 270, 907),
    ]
    found = page.headings(items, 2296, 4080, (140, 2250))
    assert [(h["number"], h["title"]) for h in found] == [
        ("231", "ALLELUIA! HURRY, THE LORD IS NEAR"), ("232", "ADVENT LAMB OF GOD")]
    assert [h["continued"] for h in found] == [True, False]  # the first is the top of the hymn's second page
    assert found[1]["y_top"] == round(1407 / 4080, 4) and found[1]["y_bottom"] == round(1491 / 4080, 4)


def test_the_page_of_one_song_has_its_own_heading_only():
    items = [
        _line("BLESSED VIRGIN MARY", 421, 60, 1533, 1911),
        _line("BLESSED VIR", 425, 61, 2020, 2249),  # the neighbouring page
        {**_line("Holy Is His NAME", 530, 73, 876, 1352), "bottom": 637}, _line("379", 579, 83, 284, 424),
        _line("Verses (= ca. 84)", 716, 60, 294, 645), _line("1. My", 934, 58, 412, 543),
        _line("2. He has mer - cy", 984, 52, 412, 794), _line("Descant (Verse 2 only)", 2329, 54, 382, 768),
        _line("2. and has lift - ed up the meek and the low - ly.", 2151, 60, 561, 1802),
        _line("379", 1200, 84, 2100, 2240),  # a number on the neighbouring page
    ]
    found = page.headings(items, 2252, 4000, (0, 1980))
    assert [(h["number"], h["title"], h["continued"]) for h in found] == [("379", "Holy Is His NAME", False)]
    # The hymn's second page: its running head is a heading that goes on from before.
    running = [_line("379–HOLY IS HIS NAME, cont. (2)", 530, 46, 1402, 1995), _line("2. re-mem - ber", 722, 54, 667, 1030),
               _line("and his mer-cy", 946, 56, 612, 948)]
    assert page.headings(running, 2252, 4000) == [
        {"y_top": 0.1325, "y_bottom": 0.144, "number": "379", "title": "HOLY IS HIS NAME", "continued": True}]


def test_a_title_without_a_number_counts_only_when_large_and_in_the_middle():
    items = [_line("A Song of Praise", 100, 90, 700, 1300), _line("Words and music: Somebody", 220, 50, 1300, 1900)]
    items += [_line(f"la la la line {i}", 400 + 120 * i, 50, 200, 1800) for i in range(8)]
    found = page.headings(items, 2000, 3000)
    assert [(h["number"], h["title"]) for h in found] == [(None, "A Song of Praise")]
    assert page.headings([], 2000, 3000) == []


# ---------------------------------------------------------------- key and time of the page

def _xml(parts, beats=None, printed=False, divisions=2, clefs=None):
    """parts: per staff its lines, each a list of measures, each "k2 E4:1 F#4:1 +C4:1 ..." (lengths in
    eighths; "+" a note of the same chord as the note before). clefs: per staff "G" or "F"."""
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
                    time = f"<time><beats>{beats[0]}</beats><beat-type>{beats[1]}</beat-type></time>" if beats else ""
                    text += f"<attributes><divisions>{divisions}</divisions>{'' if printed else time}</attributes>"
                    sign = (clefs or "G" * len(parts))[index]
                    text += (f"<attributes><clef><sign>{sign}</sign><line>{2 if sign == 'G' else 4}</line></clef>"
                             f"{time if printed else ''}</attributes>")
                for token in measure.split():
                    if token.startswith("k"):
                        text += f"<attributes><key><fifths>{token[1:]}</fifths></key></attributes>"
                        continue
                    chord = "<chord/>" if token.startswith("+") else ""
                    name, length = token.lstrip("+").split(":")
                    step, alter, octave = name[0], 1 if "#" in name else 0, name[-1]
                    pitch = "<rest/>" if name == "r" else (f"<pitch><step>{step}</step>{f'<alter>{alter}</alter>' if alter else ''}"
                                                           f"<octave>{octave}</octave></pitch>")
                    text += f"<note>{chord}{pitch}<duration>{length}</duration><voice>1</voice></note>"
                text += "</measure>"
        text += "</part>"
    return text + "</score-partwise>"


def _song(tmp_path, text, **more):
    path = tmp_path / "page.musicxml"
    path.write_text(text, encoding="utf-8")
    return musicxml_to_song(str(path), **more)


def test_the_key_of_the_page_is_not_the_one_its_first_line_alone_shows(tmp_path):
    # The first line was read in two flats (a slice of the next page in front of it), the rest in one sharp.
    lines = [["k-2 G4:4 A4:4", "B4:8"], ["k1 G4:4 A4:4", "B4:8"], ["G4:8", "A4:8"], ["G4:8", "A4:8"]]
    song = _song(tmp_path, _xml([lines], beats=(4, 4)))
    assert song["key"] == {"sharps": 1}
    assert all("key" not in measure for measure in song["measures"])
    # Two staves that both show the first key: believed (a key that changes at the second line).
    text = _xml([lines, lines], beats=(4, 4))
    assert settle_keys(text) == text
    # A key that changes and stays is left alone.
    later = [["k1 G4:8"], ["k1 G4:8"], ["k-1 G4:8"], ["G4:8"]]
    assert settle_keys(_xml([later])) == _xml([later])


SIX_EIGHT = ["E4:1 F#4:1 G4:1 F#4:1 E4:1 D4:1", "E4:6", "B4:1 A4:1 B4:1 C5:3", "A4:1 G4:1 A4:1 B4:3",
             "G4:2 A4:1 B4:3", "E4:6"]


def test_measures_in_two_dotted_quarters_are_six_eight(tmp_path):
    # The engine saw no time signature and made up 3/4 from the lengths of the measures.
    song = _song(tmp_path, _xml([[SIX_EIGHT, SIX_EIGHT]], beats=(3, 4)))
    assert song["time"] == {"beats": 6, "beatType": 8}
    assert song["problems"] == []
    # Three quarters a measure, on the beats: 3/4.
    waltz = ["G4:2 A4:2 B4:2", "C5:4 B4:2", "A4:2 G4:2 A4:2", "B4:6", "G4:2 A4:2 B4:2", "G4:6"]
    assert _song(tmp_path, _xml([[waltz, waltz]], beats=(3, 4)))["time"] == {"beats": 3, "beatType": 4}


def test_a_printed_time_signature_counts_before_the_made_up_one(tmp_path):
    # Part 1 came with a made-up 4/4; part 2 shows the printed 6/8.
    text = _xml([[SIX_EIGHT]], beats=(4, 4)).replace("</score-partwise>", "")
    second = _xml([[SIX_EIGHT]], beats=(6, 8), printed=True)
    part = second[second.index('<part id="P1">'):second.index("</score-partwise>")].replace('id="P1"', 'id="P2"')
    text = text.replace("</part-list>", "<score-part id='P2'><part-name>Voice</part-name></score-part></part-list>") + part
    song = _song(tmp_path, text + "</score-partwise>")
    assert song["time"] == {"beats": 6, "beatType": 8} and song["timeKnown"]


def test_a_melody_read_twice_is_kept_once():
    line = [{"onset": float(i), "midi": 60 + i % 5} for i in range(12)]
    other = [{"onset": float(i), "midi": 50} for i in range(12)]
    assert without_copies([line, [dict(n) for n in line], other]) == [line, other]
    assert without_copies([line[:3], line[:3]]) == [line[:3], line[:3]]  # too short to tell


def test_a_choir_page_with_the_melody_alone_on_its_first_line(tmp_path):
    """reader.py read the melody's line on the treble staff (the bass staff rests there); then soprano
    and alto over tenor and bass. Only the soprano sings the melody; the parts are S, A, T, B."""
    treble = [["G4:8", "A4:8"], ["B4:8 +G4:8", "C5:8 +E4:8"]]
    bass = [["r:8", "r:8"], ["D3:8 +G2:8", "C3:8 +A2:8"]]
    hymn = {"kind": "hymn", "voices": "choir", "slots": 2, "systems": [{"melody": True}, {"melody": False}]}
    song = _song(tmp_path, _xml([treble, bass], beats=(4, 4), clefs="GF"), hymn=hymn)
    assert [part["id"] for part in song["parts"]] == ["S", "A", "T", "B"]
    soprano, alto, tenor, low = (part["notes"] for part in song["parts"])
    assert [n["name"] for n in soprano] == ["G4", "A4", "B4", "C5"]
    assert [n["name"] for n in alto] == ["G4", "E4"]  # nothing where the melody is alone
    assert [n["name"] for n in tenor] == ["D3", "C3"] and [n["name"] for n in low] == ["G2", "A2"]
    # Melody and harmony: one voice per staff, named in order.
    hymn = {"kind": "hymn", "voices": "parts", "slots": 2, "systems": []}
    song = _song(tmp_path, _xml([[["G4:8", "A4:8"]], [["E4:8", "F#4:8"]]], beats=(4, 4)), hymn=hymn)
    assert [(p["id"], [n["name"] for n in p["notes"]]) for p in song["parts"]] == [("P1", ["G4", "A4"]), ("P2", ["E4", "F#4"])]


# ---------------------------------------------------------------- POST /layout

@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("CHOIR_API_KEY", "test-key")
    monkeypatch.setenv("CHOIR_MAINTENANCE_FILE", "/nonexistent/choir-maintenance")
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    return TestClient(main.app)


def _picture(tmp_path, name="page.jpg"):
    picture = np.full((1600, 1100, 3), 235, np.uint8)
    cv2.putText(picture, "231", (90, 180), cv2.FONT_HERSHEY_DUPLEX, 3.0, (20, 20, 20), 6)
    cv2.putText(picture, "MORNING SONG", (330, 175), cv2.FONT_HERSHEY_DUPLEX, 2.0, (20, 20, 20), 4)
    for row in range(4):
        cv2.putText(picture, "sing to the Lord a new song", (120, 330 + 70 * row), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (20, 20, 20), 2)
    cv2.putText(picture, "EVENING HYMN", (330, 875), cv2.FONT_HERSHEY_DUPLEX, 2.0, (20, 20, 20), 4)
    cv2.putText(picture, "232", (850, 880), cv2.FONT_HERSHEY_DUPLEX, 3.0, (20, 20, 20), 6)
    for row in range(4):
        cv2.putText(picture, "praise him in the evening", (120, 1030 + 70 * row), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (20, 20, 20), 2)
    path = tmp_path / name
    cv2.imwrite(str(path), picture)
    return path


def test_layout_finds_two_songs_on_a_made_up_page(client, tmp_path):
    photo = _picture(tmp_path)
    response = client.post("/layout", files={"photo": ("page.jpg", photo.read_bytes())}, headers={"X-API-Key": "test-key"})
    assert response.status_code == 200
    answer = response.json()
    assert set(answer) == {"headings", "height", "width"} and (answer["width"], answer["height"]) == (1100, 1600)
    assert [h["number"] for h in answer["headings"]] == ["231", "232"]
    first, second = answer["headings"]
    assert set(first) == {"y_top", "y_bottom", "number", "title", "continued"} and not first["continued"]
    assert 0 < first["y_top"] < first["y_bottom"] < 0.15 and 0.45 < second["y_top"] < second["y_bottom"] < 0.6
    assert "EVENING" in (second["title"] or "")


def test_layout_needs_the_key_and_a_picture(client, tmp_path):
    photo = _picture(tmp_path)
    assert client.post("/layout", files={"photo": ("page.jpg", photo.read_bytes())}).status_code == 401
    assert client.post("/layout", files={"photo": ("page.jpg", photo.read_bytes())}, headers={"X-API-Key": "no"}).status_code == 401
    assert client.post("/layout", files={"photo": ("a.pdf", b"x")}, headers={"X-API-Key": "test-key"}).status_code == 415
    assert client.post("/layout", files={"photo": ("a.jpg", b"not a picture")}, headers={"X-API-Key": "test-key"}).status_code == 415


def test_layout_is_counted_apart_from_reading(client, monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, "find_headings", lambda path: {"headings": [], "height": 10, "width": 10})
    main.MAX_PER_HOUR = 1
    main.LAYOUT_PER_HOUR = 2
    send = lambda where, name="a.pdf": client.post(where, files={"photo": (name, b"x")},
                                                     headers={"X-API-Key": "test-key", "CF-Connecting-IP": "3.3.3.3"})
    assert send("/layout").status_code == 415 and send("/layout").status_code == 415  # counted, refused as a PDF
    third = send("/layout")
    assert third.status_code == 429 and third.json()["reason"] == "limit"
    assert send("/analyze").status_code == 415  # reading has its own count, untouched by the looks
    assert send("/analyze").status_code == 429


def test_layout_turns_the_photo_by_its_orientation(client, tmp_path, monkeypatch):
    from PIL import Image
    path = tmp_path / "turned.jpg"
    picture = Image.new("RGB", (400, 300), "white")
    exif = Image.Exif()
    exif[274] = 6  # taken with the phone on its side
    picture.save(path, exif=exif)
    from app.headings import upright_picture
    shown, size = upright_picture(str(path))
    assert shown.shape[:2] == (400, 300) and size == (300, 400)
    # Read smaller, the size of the photo as sent is still known.
    shown, size = upright_picture(str(path), 200)
    assert max(shown.shape[:2]) == 200 and size == (300, 400)
    answer = client.post("/layout", files={"photo": ("turned.jpg", path.read_bytes())}, headers={"X-API-Key": "test-key"}).json()
    assert (answer["width"], answer["height"]) == (300, 400) and answer["headings"] == []


# ---------------------------------------------------------------- the staves reader.py keeps

def _reader():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("choir_reader", Path(__file__).parent.parent / "app" / "reader.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reader_keeps_the_staves_of_the_page_itself():
    from homr.model import Staff, StaffPoint
    reader = _reader()
    picture = np.full((1400, 2000, 3), 230, np.uint8)
    picture[:, :160] = 175  # the page before, curving away in shadow
    picture[:, 1790:] = 180  # the next page

    def staff(x0, x1, top, shade=30):
        lines = [top + 16 * i for i in range(5)]
        for y in lines:
            cv2.line(picture, (x0, y), (x1, y), (shade, shade, shade), 2)
        return Staff([StaffPoint(float(x), [float(y) for y in lines], 0.0) for x in range(x0, x1 + 1, 10)])

    real = [staff(300, 1700, 200), staff(300, 1700, 500), staff(300, 1700, 1100)]
    ghost = staff(300, 1700, 350, shade=215)  # the back of the page showing through
    slice_ = staff(1820, 1995, 800)  # the neighbouring page at the right edge
    run_on = staff(0, 1700, 800)  # a staff of this page the engine ran on into the page before
    ordered = sorted([*real, ghost, slice_, run_on], key=lambda s: s.min_y)
    kept, changed = reader._clean(ordered, picture)
    assert changed and len(kept) == 4 and ghost not in kept and slice_ not in kept
    assert all(s.min_x >= 300 - 2 * 16 - 10 for s in kept)  # cut back to the column of staves
    assert [s.min_y for s in kept] == sorted(s.min_y for s in kept)
    # A page with nothing to put right is given back as it was.
    again, changed = reader._clean(real, picture)
    assert not changed and again == real


def test_a_line_of_one_staff_loses_the_measure_with_nothing_in_it():
    from homr.transformer.vocabulary import EncodedSymbol
    reader = _reader()
    line = [EncodedSymbol(r) for r in ("clef_G2", "note_4", "barline", "note_4", "barline", "barline", "repeatEnd", "note_4", "barline")]
    assert [s.rhythm for s in reader._without_empty_measures(line)] == \
        ["clef_G2", "note_4", "barline", "note_4", "barline", "repeatEnd", "note_4", "barline"]


# ---------------------------------------------------------------- what the review found

def test_two_treble_staves_without_names_are_melody_and_harmony(tmp_path):
    """No name was read and no staff is in the bass clef: never a choir, so the upper staff is not
    dropped as a descant and the parts are P1 (the melody) and P2 (the harmony)."""
    hymn = {"kind": "hymn", "voices": "choir", "slots": 2, "systems": [{"melody": False}]}
    melody, harmony = [["G4:4 A4:4", "B4:8"]], [["E4:4 F#4:4", "G4:8"]]
    song = _song(tmp_path, _xml([melody, harmony], beats=(4, 4), clefs="GG"), hymn=hymn)
    assert [(p["id"], [n["name"] for n in p["notes"]]) for p in song["parts"]] == \
        [("P1", ["G4", "A4", "B4"]), ("P2", ["E4", "F#4", "G4"])]
    # A staff with no note at all is no part.
    hymn = {"kind": "hymn", "voices": "parts", "slots": 2, "systems": []}
    song = _song(tmp_path, _xml([melody, [["r:8", "r:8"]]], beats=(4, 4)), hymn=hymn)
    assert [p["id"] for p in song["parts"]] == ["P1"]


def test_two_choir_systems_whose_barlines_line_up_stay_two():
    # Treble and bass joined, twice; the lower staff of the first pair has its bars where the next pair has.
    plan = page.plan([_staff(joined=True), _staff(aligned=True), _staff(joined=True), _staff()])
    assert [s["staves"] for s in plan["systems"]] == [[0, 1], [2, 3]]
    # Two staves standing alone are taken together only when they stand as close as joined staves do.
    near = dict(_staff(aligned=True), gap=1.2)
    far = dict(_staff(aligned=True), gap=3.5)
    joined = dict(_staff(joined=True), gap=1.0)
    plan = page.plan([joined, dict(_staff(), gap=3.0), far, dict(_staff(), gap=3.0), near, _staff()])
    assert [s["staves"] for s in plan["systems"]] == [[0, 1], [2], [3], [4, 5]]


def test_names_marks_credits_and_a_descants_words_are_not_sung():
    def box(top, height=40):
        return {"x0": 100, "x1": 1900, "top0": top, "top1": top, "bottom0": top + height, "bottom1": top + height}

    report = {"kind": "hymn", "systems": [
        {"sung": [box(200)], "dropped": []},
        {"sung": [box(800)], "dropped": [box(500)]},  # a descant over the melody
    ]}
    items = [_line(text, top, 20, 150, 900) for text, top in [
        ("1. Tell out my soul", 260), ("2. Tell out my soul", 290), ("Descant", 470), ("the words of the descant", 560),
        ("Fine", 850), ("to Verses", 860), ("(Final time)", 455), ("Text: Magnificat, Luke 1", 1000),
        ("Tenor", 760), ("great is his name", 860), ("a footnote far below the music", 1500),
    ]]
    items.append(_line("232 ADVENT LAMB OF GOD", 300, 40, 300, 1200))  # the next song's heading
    items.append(_line("the next page's words", 270, 20, 0, 60))  # beside the staves: the page before
    items.append(_line("2.", 290, 20, 30, 55))  # a verse number in the margin stays
    items.append(_line("e", 210, 15, 500, 515))  # a note head on the staff read as a letter
    items.append(_line("8", 236, 16, 300, 312))  # the figure under a clef, just at the staff
    kept = [item["text"] for item in page.words_to_sing(items, report) if not item.get("title_only")]
    assert [item["text"] for item in page.words_to_sing(items, report) if item.get("title_only")] == ["232 ADVENT LAMB OF GOD"]
    assert kept == ["1. Tell out my soul", "2. Tell out my soul", "great is his name", "2."]
    assert page.words_to_sing(items, None) == items  # any other page: as it was


def test_no_note_lasts_no_time(tmp_path):
    # The engine gave the last note of the first measure no length, and one in the middle of the second.
    text = _xml([[["G4:4 A4:2 B4:0", "C5:0 D5:4 E5:4"]]], beats=(4, 4))
    song = _song(tmp_path, text)
    notes = song["parts"][0]["notes"]
    assert all(n["duration"] > 0 for n in notes)
    assert [(n["name"], n["duration"]) for n in notes] == [("G4", 2.0), ("A4", 1.0), ("B4", 1.0), ("D5", 2.0), ("E5", 2.0)]
    assert [n["id"] for n in notes] == [f"P1{i}" for i in range(5)]


def test_titles_read_in_odd_casing_are_written_plainly():
    assert page.tidy_title("Holy Is His NaMe") == "Holy Is His Name"
    assert page.tidy_title("ALLELUIA! HURRY, THE LORd Is NEAR") == "ALLELUIA! HURRY, THE LORD IS NEAR"
    assert page.tidy_title("231—ADVENT LAMB OF GOD, cont.") == "231—ADVENT LAMB OF GOD"
    assert page.tidy_title("Morning Has Broken") == "Morning Has Broken"
    assert page.tidy_title("성가 MacDonald") == "성가 MacDonald"


def _placed_xml(staves):
    """staves: per staff (clef sign, y of its notes, measures of (x, upper pitch, lower pitch) quarter notes)."""
    text = "<?xml version='1.0' encoding='utf-8'?><score-partwise version='4.0'><part-list>"
    text += "".join(f"<score-part id='P{i + 1}'><part-name>Voice</part-name></score-part>" for i in range(len(staves)))
    text += "</part-list>"
    for index, (sign, y, measures) in enumerate(staves):
        text += f'<part id="P{index + 1}">'
        for number, notes in enumerate(measures, start=1):
            text += f'<measure number="{number}">'
            if number == 1:
                text += (f"<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                         f"<clef><sign>{sign}</sign><line>{2 if sign == 'G' else 4}</line></clef></attributes>")
            for x, upper, lower in notes:
                for chord, name in (("", upper), ("<chord/>", lower)):
                    text += (f"<note>{chord}<pitch><step>{name[0]}</step><octave>{name[-1]}</octave></pitch>"
                             f"<duration>1</duration><voice>1</voice><!-- imgpos: {x}, {y} --></note>")
            text += "</measure>"
        text += "</part>"
    return text + "</score-partwise>"


def test_the_words_between_the_choirs_staves_are_the_sopranos_and_the_altos(tmp_path):
    """A hymnal choir page reader.py grouped itself: the treble staff (soprano, alto) and the bass staff
    (tenor, bass) are two parts of the file. The words printed between them are sung by the soprano,
    syllable by syllable where they stand, and the alto sings them too."""
    from app.lyrics import add_lyrics, share_with_alto
    xs = [[300, 450, 600, 750], [950, 1100, 1250, 1400]]
    treble = [[(x, "G4", "E4") for x in row] for row in xs]
    bass = [[(x, "C3", "C2") for x in row] for row in xs]
    text = _placed_xml([("G", 200, treble), ("F", 520, bass)])
    hymn = {"kind": "hymn", "voices": "choir", "slots": 2, "systems": [{"melody": False}]}
    syllables = ["Ho-", "ly,", "ho-", "ly", "is", "his", "name", "now"]
    words = [_line(word, 330, 30, x - 30, x + 30) for word, x in zip(syllables, [x for row in xs for x in row])]

    song = add_lyrics(_song(tmp_path, text, hymn=hymn), text, words, parts_as_staves=True)
    share_with_alto(song)
    soprano, alto, tenor, _ = (part["notes"] for part in song["parts"])
    assert [n.get("lyrics", {}).get("1") for n in soprano] == syllables
    assert [n.get("lyrics", {}).get("1") for n in alto] == syllables
    assert not any(n.get("lyrics") for n in tenor)
    # Read as before (the two parts taken for one staff), the words above the middle of the system were lost.
    before = add_lyrics(_song(tmp_path, text, hymn=hymn), text, words)
    assert not any(n.get("lyrics") for n in before["parts"][0]["notes"])


# ---------------------------------------------------------------- what a staff that is not there leaves behind

def _note(measure, lyrics=None):
    note = {"measure": measure, "beat": 1.0, "onset": 4.0 * (measure - 1), "duration": 4.0, "midi": 65}
    if lyrics:
        note["lyrics"] = lyrics
    return note


def test_measures_at_the_end_with_no_note_are_left_out_with_their_key():
    from app.convert import without_empty_end
    measures = [{"number": n, "start": 4.0 * (n - 1), "length": 4.0} for n in range(1, 13)]
    measures[9]["key"] = {"sharps": 1}  # misread on a staff that was not there
    song = {"measures": measures, "parts": [{"id": "S", "notes": [_note(n) for n in range(1, 10)]}],
            "problems": [{"measure": 12, "expected": 4, "actual": 2}]}
    song = without_empty_end(song)
    assert [m["number"] for m in song["measures"]] == list(range(1, 10))
    assert not any(m.get("key") for m in song["measures"]) and song["problems"] == []


def test_a_measure_of_rests_between_notes_stays():
    from app.convert import without_empty_end
    measures = [{"number": n, "start": 4.0 * (n - 1), "length": 4.0} for n in range(1, 5)]
    song = {"measures": measures, "parts": [{"id": "S", "notes": [_note(1), _note(2), _note(4)]}]}
    assert len(without_empty_end(song)["measures"]) == 4


def test_words_printed_once_after_the_verses_are_verse_one():
    from app.lyrics import _lone_line_first
    melody = [_note(1, {"1": "An-", "2": "Shep-", "3": "Come", "4": "See"}), _note(2, {"1": "gels", "2": "herds"}),
              _note(3, {"2": "Glo"}), _note(4)]
    _lone_line_first(melody)
    assert melody[2]["lyrics"] == {"1": "Glo"}
    assert melody[1]["lyrics"] == {"1": "gels", "2": "herds"}


def _page(lengths, sung, keys=None):
    measures, start = [], 0.0
    for number, length in enumerate(lengths, 1):
        measures.append({"number": number, "start": start, "length": length})
        start += length
    for number, sharps in (keys or {}).items():
        measures[number - 1]["key"] = {"sharps": sharps}
    return {"time": {"beats": 4, "beatType": 4}, "measures": measures,
            "parts": [{"id": "S", "notes": [_note(n) for n in sung]}], "problems": []}


def test_one_empty_measure_at_the_end_with_a_key_of_its_own_is_left_out():
    from app.convert import without_empty_end
    song = without_empty_end(_page([4] * 10, range(1, 10), {10: 0}))
    assert len(song["measures"]) == 9
    assert len(without_empty_end(_page([4] * 10, range(1, 10)))["measures"]) == 10, "a measure of rests without one stays"


def test_slivers_after_the_last_full_measure_beginning_with_a_key_are_left_out():
    # The shape seen on a phone: nine full measures, then from a key of one sharp on, half-beat
    # measures with a stray note or two and an empty full one.
    from app.convert import without_empty_end
    song = _page([4] * 9 + [0.5, 0.5, 0.5, 0.5, 4, 0.5, 0.5], [*range(1, 10), 10, 11, 12, 13, 15, 16], {10: 1})
    song = without_empty_end(song)
    assert len(song["measures"]) == 9 and max(n["measure"] for n in song["parts"][0]["notes"]) == 9


def test_a_short_measure_at_the_end_without_a_new_key_stays():
    from app.convert import without_empty_end
    assert len(without_empty_end(_page([4] * 9 + [1], range(1, 11)))["measures"]) == 10  # cut by the page turn
    assert len(without_empty_end(_page([4] * 9 + [0.5, 0.5], range(1, 12)))["measures"]) == 11


def test_a_small_word_alone_at_the_end_of_a_row_is_looked_for_again():
    # The reader overlooked "o!" far right of "De" (row 2 stops short of row 1). The stand-in reader
    # "finds" it in the strip cut from the end of that row; it comes back in the page's own places.
    from types import SimpleNamespace
    from app import lyrics

    def line(text, left, right, y, height=40):
        return {"text": text, "score": 0.99, "left": left, "right": right, "top": y - height / 2, "bottom": y + height / 2,
                "y": y, "height": height, "slope": None}

    items = [line("in ex-cel-sis De - o! Glo", 100, 1500, 300), line("in ex-cel-sis De", 100, 900, 900),
             line("Text: trad.", 100, 1450, 1400)]
    picture = np.full((1600, 1600, 3), 255, dtype=np.uint8)
    seen = []

    def reader(sheet):
        seen.append(sheet.shape)
        # The strip of row 2 begins at x = 900 - 5 * 40 = 700, y = 880 - 20 = 860, with a margin of 60.
        x, y = 1200 - 700 + 60, 900 - 860 + 60
        return SimpleNamespace(txts=["o!"], scores=[0.98], boxes=[[[x, y - 15], [x + 40, y - 15], [x + 40, y + 15], [x, y + 15]]],
                               word_results=None)

    found = lyrics._row_ends(reader, picture, items)
    assert len(seen) == 1, "one look for the whole page"
    added = found[len(items):]
    assert [item["text"] for item in added] == ["o!"]
    assert abs(added[0]["left"] - 1200) < 1 and abs(added[0]["y"] - 900) < 1


def test_a_hole_after_a_syllable_that_says_more_is_to_come_is_looked_at_again():
    # "mer -      ful, and": the reader overlooked "ci". The hole is read again together with the
    # words on both sides; what stands between them in that reading is put into the hole.
    from types import SimpleNamespace
    from app import lyrics

    def line(text, left, right, y, height=40):
        return {"text": text, "score": 0.99, "left": left, "right": right, "top": y - height / 2, "bottom": y + height / 2,
                "y": y, "height": height, "slope": None}

    items = [line("mer -", 400, 500, 300), line("ful,", 620, 700, 300), line("and", 760, 1500, 300),
             line("par - dons all our sins.", 100, 1500, 600), line("Text: trad.", 100, 1500, 900)]
    picture = np.full((1000, 1600, 3), 255, dtype=np.uint8)

    def reader(sheet):
        # The strip begins at the word before the hole (x = 400, y = 280 - 20), with a margin of 60.
        return SimpleNamespace(txts=["mer - ci - ful,"], scores=[0.97], word_results=None,
                               boxes=[[[60, 65], [360, 65], [360, 95], [60, 95]]])

    added = lyrics._row_ends(reader, picture, items)[len(items):]
    assert [item["text"] for item in added] == ["ci -"]
    assert 500 < added[0]["left"] < added[0]["right"] < 620 and added[0]["y"] == 300

    # A reading that does not hold the words on both sides is not trusted.
    def other(sheet):
        return SimpleNamespace(txts=["mer - ci"], scores=[0.97], word_results=None, boxes=[[[60, 65], [300, 65], [300, 95], [60, 95]]])
    assert lyrics._row_ends(other, picture, items) == items


def test_a_bass_staff_named_for_the_tenor_alone_is_sung_by_the_tenor_alone(tmp_path):
    """Soprano and alto on the treble staff, "Tenor" at the bass staff and no bass: three voices.
    Without a name, or with both named, the one line of the bass staff is both men's (as it was)."""
    staves = [{"x0": 300, "x1": 1900, "top": 1000, "bottom": 1100}, {"x0": 300, "x1": 1900, "top": 1300, "bottom": 1400}]
    at = lambda text, y: {"text": text, "left": 310, "right": 450, "top": y, "bottom": y + 40}  # noqa: E731
    assert page.lone_men(staves, [at("Soprano", 940), at("Alto/Contralto", 1110), at("Tenor", 1410)]) == "tenor"
    assert page.lone_men(staves, [at("Tenor/Bass", 1410)]) is None
    assert page.lone_men(staves, [at("Tenor", 1250), at("Bass", 1410)]) is None
    assert page.lone_men(staves, [at("Men", 1410)]) is None
    assert page.lone_men(staves, [at("Soprano", 940)]) is None

    women, men = [["G4:4 A4:4", "B4:8"]], [["E3:4 F#3:4", "G3:8"]]
    xml = _xml([women, men], beats=(4, 4), clefs="GF")
    hymn = {"kind": "hymn", "voices": "choir", "slots": 2, "systems": [{"melody": False}]}
    notes = lambda song: {p["id"]: [n["name"] for n in p["notes"]] for p in song["parts"]}  # noqa: E731
    assert notes(_song(tmp_path, xml, hymn=hymn))["B"] == ["E3", "F#3", "G3"]
    named = notes(_song(tmp_path, xml, hymn={**hymn, "men": "tenor"}))
    assert named["T"] == ["E3", "F#3", "G3"] and named["B"] == []


def test_staves_with_their_barlines_at_other_places_are_lines_one_after_the_other():
    # What runs down beside both (the fold of the book) does not make them one system.
    assert page.apart([100, 300, 520, 700, 900], [100, 240, 430, 610, 800, 900], 10, 100, 900)
    # Sung together: the barlines stand in the same places.
    assert not page.apart([100, 300, 520, 700, 900], [100, 302, 518, 701, 900], 10, 100, 900)
    # Too few barlines to tell.
    assert not page.apart([100, 500, 900], [100, 300, 900], 10, 100, 900)
