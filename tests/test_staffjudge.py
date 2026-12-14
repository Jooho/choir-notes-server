"""Which staves found on a photo are printed on the page (app/staffjudge.py). Made-up cards only."""
from app import staffjudge

PAGE = {"width": 1900, "height": 3500}


def staff(top, x0=200, x1=1800, ink=0.35, bars=5, notes=20, unit=20):
    return {"x0": x0, "x1": x1, "top": top, "bottom": top + 4 * unit, "unit": unit, "ink": ink, "bars": bars, "notes": notes}


def test_real_staves_are_kept():
    cards = [staff(500), staff(800), staff(1100), staff(1400)]
    assert staffjudge.kept(cards, PAGE) == [True] * 4


def test_the_back_of_the_page_is_dropped_even_in_shadow():
    # Judged against the paper around it: in the shadowed lower half a show-through staff is as
    # light against its own paper as anywhere, though darker than the bright paper above.
    cards = [staff(500), staff(800, ink=0.94, bars=0, notes=3), staff(1100), staff(2900, ink=0.93, bars=0, notes=3)]
    assert staffjudge.judge(cards, PAGE) == [(True, ""), (False, "faint"), (True, ""), (False, "faint")]


def test_a_dim_photo_keeps_its_light_staves():
    cards = [staff(500, ink=0.84), staff(800, ink=0.81), staff(1100, ink=0.66)]
    assert staffjudge.kept(cards, PAGE) == [True] * 3


def test_a_shadow_or_a_scrap_without_barlines_is_dropped():
    cards = [staff(500), staff(800), staff(3300, x0=50, x1=520, ink=0.59, bars=0, notes=1)]
    assert staffjudge.judge(cards, PAGE)[2] == (False, "stub")


def test_a_short_last_line_with_its_notes_is_music_even_without_a_barline_found():
    cards = [staff(500), staff(800), staff(1100, x1=500, bars=0, notes=6)]
    assert staffjudge.kept(cards, PAGE) == [True] * 3


def test_a_short_staff_with_barlines_is_music():
    cards = [staff(500), staff(800), staff(1100, x1=700, bars=2, notes=6)]
    assert staffjudge.kept(cards, PAGE) == [True] * 3


def test_a_slice_of_the_neighbouring_page_is_dropped():
    cards = [staff(500), staff(800), staff(1100, x0=1760, x1=1890, bars=1)]
    assert staffjudge.judge(cards, PAGE)[2] == (False, "off the page")


def test_one_staff_alone_is_kept():
    assert staffjudge.kept([staff(500, ink=0.95, bars=0)], PAGE) == [True]


def test_every_limit_is_in_one_table():
    assert set(staffjudge.LIMITS) == {"faint_ink", "faint_share", "soft_ink", "soft_share", "soft_notes", "stub_width", "stub_bars", "stub_notes", "off_inside", "edge_width"}
    loose = staffjudge.kept([staff(500), staff(800, ink=0.94, bars=0)], PAGE, {"faint_ink": 0.99})
    assert loose == [True, True]


def test_a_page_with_many_ghosts_still_knows_its_usual_staff():
    # Four real staves, three from the back below them: the usual contrast is the real staves'.
    cards = [staff(800, ink=0.6), staff(1150, ink=0.61), staff(1450, ink=0.57), staff(1730, ink=0.51),
             staff(2260, ink=0.93, bars=0, notes=3), staff(2510, ink=0.93, bars=0, notes=5), staff(2930, ink=0.93, bars=0, notes=3)]
    assert staffjudge.kept(cards, PAGE) == [True] * 4 + [False] * 3


def test_somewhat_faint_with_no_barline_and_few_notes_is_no_staff():
    cards = [staff(500, ink=0.7), staff(800, ink=0.7), staff(1100, ink=0.88, bars=0, notes=4)]
    assert staffjudge.judge(cards, PAGE)[2] == (False, "faint, no barlines")


def test_a_light_staff_with_barlines_is_kept():
    cards = [staff(500, ink=0.6), staff(800, ink=0.84, bars=4, notes=8), staff(1100, ink=0.81, bars=9, notes=16)]
    assert staffjudge.kept(cards, PAGE) == [True] * 3
