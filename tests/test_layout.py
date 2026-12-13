"""Telling a choir page with a piano part from a hymn page, by how the staves are joined."""
from app.layout import slots_of, systems_of

LEFT = [0.0]
THROUGH = [0.0, 0.01, 0.3, 0.51, 0.73, 1.0]


def test_a_hymn_page_is_left_alone():
    # Two systems of two staves; the words stand between them, so only the left line joins.
    assert systems_of([LEFT, [], LEFT]) is None
    # Also when its barlines do run through.
    assert systems_of([THROUGH, [], THROUGH]) is None


def test_a_piano_piece_is_left_alone():
    assert systems_of([THROUGH, [], THROUGH, [], THROUGH]) is None


def test_choir_above_piano():
    # Piano alone, then twice soprano + bass above the piano.
    joins = [THROUGH, [], LEFT, LEFT, THROUGH, [], [0.0, -0.0], [0.01], [0.0, 0.3, 0.55, 0.79]]
    systems = systems_of(joins)
    assert [(s["sung"], s["piano"]) for s in systems] == [([], [0, 1]), ([2, 3], [4, 5]), ([6, 7], [8, 9])]
    assert slots_of(systems) == 2


def test_one_sung_staff_above_the_piano():
    systems = systems_of([LEFT, THROUGH, [], LEFT, LEFT, THROUGH])
    assert [(s["sung"], s["piano"]) for s in systems] == [([0], [1, 2]), ([3, 4], [5, 6])]


def test_the_choir_alone_between_systems_with_piano():
    systems = systems_of([LEFT, LEFT, THROUGH, [], LEFT])
    assert [(s["sung"], s["piano"]) for s in systems] == [([0, 1], [2, 3]), ([4, 5], [])]


def test_a_page_that_is_not_clear_is_left_alone():
    assert systems_of([]) is None
    assert systems_of([LEFT]) is None
    # A staff on its own.
    assert systems_of([LEFT, LEFT, THROUGH, []]) is None
    # Three staves tied together without a piano pair at the bottom: the hymn page read in threes.
    assert systems_of([LEFT, LEFT, [], LEFT, LEFT]) is None
    # Joined through at the top instead of the bottom.
    assert systems_of([THROUGH, LEFT, LEFT]) is None


# --- A piano piece with no singers ---------------------------------------------------------

from app.layout import joined_in_pairs, piano_solo  # noqa: E402

# Three systems of a piano piece, joined the way the engine sees them.
PIANO_PAGE = [THROUGH, [], THROUGH, [], THROUGH]
# What the notes of a staff look like: how many start together at each moment, lowest, highest.
CHORDS = {"together": [3, 1, 2, 3, 1, 4, 2, 3, 1, 3, 2, 3, 1, 1, 3, 2], "low": 53, "high": 77}
LEFT_HAND = {"together": [1] * 30 + [2] * 3, "low": 31, "high": 64}
TWO_SINGERS = {"together": [2] * 26 + [1] * 6, "low": 57, "high": 74}
TWO_SINGERS_LOW = {"together": [2] * 26 + [1] * 6, "low": 41, "high": 60}


def test_pairs_joined_all_the_way_along():
    assert joined_in_pairs(PIANO_PAGE)
    assert joined_in_pairs([THROUGH])
    # A hymn with its words between the staves: only the line at the left joins them.
    assert not joined_in_pairs([LEFT, [], LEFT])
    # Three staves, a staff on its own, or systems tied to each other.
    assert not joined_in_pairs([THROUGH, []])
    assert not joined_in_pairs([THROUGH, LEFT, THROUGH])
    assert not joined_in_pairs([])


def test_a_piano_piece_is_known():
    assert piano_solo(PIANO_PAGE, 0, [CHORDS, LEFT_HAND])
    # Either sign in the notes is enough: chords of three, or one line running over two octaves.
    assert piano_solo(PIANO_PAGE, 0, [CHORDS, TWO_SINGERS_LOW])
    assert piano_solo(PIANO_PAGE, 0, [TWO_SINGERS, LEFT_HAND])
    # A stray word or two between the staves ("dolce") does not make it a song.
    assert piano_solo(PIANO_PAGE, 2, [CHORDS, LEFT_HAND])


def test_a_hymn_joined_like_a_piano_piece_stays_a_hymn():
    # Many hymn books run the barlines through both staves, and the verses may stand elsewhere:
    # two singers on each staff still show two notes together, never three.
    assert not piano_solo(PIANO_PAGE, 0, [TWO_SINGERS, TWO_SINGERS_LOW])
    # A divided voice now and then is not a piano.
    now_and_then = {"together": [2] * 28 + [3] * 2, "low": 57, "high": 76}
    assert not piano_solo(PIANO_PAGE, 0, [now_and_then, TWO_SINGERS_LOW])
    # One voice alone on a staff keeps within what a voice can sing.
    one_voice = {"together": [1] * 30, "low": 45, "high": 62}
    assert not piano_solo(PIANO_PAGE, 0, [TWO_SINGERS, one_voice])


def test_a_page_with_words_to_sing_is_never_a_piano_piece():
    assert not piano_solo(PIANO_PAGE, 12, [CHORDS, LEFT_HAND])
    assert not piano_solo(PIANO_PAGE, 4, [CHORDS, LEFT_HAND])


def test_when_anything_is_not_known_it_is_not_a_piano_piece():
    assert not piano_solo(None, 0, [CHORDS, LEFT_HAND])
    assert not piano_solo(PIANO_PAGE, None, [CHORDS, LEFT_HAND])
    assert not piano_solo([LEFT, [], LEFT], 0, [CHORDS, LEFT_HAND])       # barlines stop between the staves
    assert not piano_solo(PIANO_PAGE, 0, [CHORDS])                        # the reading is not two staves
    assert not piano_solo(PIANO_PAGE, 0, [{"together": [3, 3, 3], "low": 50, "high": 70}, {"together": []}])  # too little to judge
