"""Which staves of a page belong together, and which of them are sung.

A hymn page is printed as systems of two staves. A choir piece with a piano part
is printed differently: the staves the choir sings from stand above the two staves
of the piano, and where the choir is silent a system shows the piano alone.

What tells them apart is how the staves are joined. Every staff of a system hangs
on one line at the left edge. The two staves of the piano are joined all the way
along as well, because their barlines run through from the upper to the lower one;
between two sung staves the words are printed, so the barlines stop.

A piano piece with no singers is a third kind of page: see piano_solo at the end.

This module only decides. It is given, for every pair of neighbouring staves, where
along the staff something joins them (0 = left end, 1 = right end), and answers with
the systems of the page. It knows nothing of the engine, so it can be tested alone.
"""
from __future__ import annotations

# A join this close to the left end is the line (or bracket, or brace) every system has.
LEFT_EDGE = 0.04
# Barlines that run through: this many joins away from the left end make a piano pair.
THROUGH_JOINS = 2


def _through(joins: list[float]) -> bool:
    return sum(1 for x in joins if x > LEFT_EDGE) >= THROUGH_JOINS


def systems_of(joins: list[list[float]]) -> list[dict] | None:
    """The systems of a page with a sung part above a piano part, or None for any other page.

    joins[i] holds the places where staff i and staff i + 1 (counted from the top of the
    page) are joined. The answer is a list of systems from the top down, each
    {"staves": [indices], "sung": [indices], "piano": [indices]}.

    None is the answer whenever the page does not clearly look like such a piece: then
    it is read the way it always was. A page counts only if at least one system has
    sung staves above a piano pair, and every system is one of
      - sung staves above a piano pair,
      - a piano pair alone,
      - sung staves alone (two or more, the piano silent).
    """
    count = len(joins) + 1
    if count < 3:
        return None
    runs: list[list[int]] = [[0]]
    for index, places in enumerate(joins):
        if places:
            runs[-1].append(index + 1)
        else:
            runs.append([index + 1])

    systems = []
    with_both = 0
    for run in runs:
        if len(run) < 2:
            return None  # a staff on its own: not this kind of page (or not read well enough)
        through = [_through(joins[index]) for index in run[:-1]]  # between run[k] and run[k + 1]
        if through[-1] and not any(through[:-1]):
            sung, piano = run[:-2], run[-2:]
        elif not any(through):
            sung, piano = run, []
        else:
            return None  # joined through somewhere else than at the bottom pair
        if sung and piano:
            with_both += 1
        systems.append({"staves": run, "sung": sung, "piano": piano})
    if not with_both:
        return None
    # Sung staves alone must not be a hymn's two staves that happened to share a page: with a
    # piano part elsewhere on the page that cannot be, so nothing more is asked here.
    return systems


def slots_of(systems: list[dict]) -> int:
    """How many sung staves the piece has: the most that any system shows."""
    return max(len(system["sung"]) for system in systems)


# --- A piano piece with no singers -------------------------------------------------------
#
# Such a page is printed as pairs of staves whose barlines run through both, like the piano
# part under a choir. That alone does not make it one: many hymn books print the four voices
# on two staves joined in exactly this way, and both kinds usually carry a brace at the left,
# so neither the barlines nor the brace tell them apart. What is relied on is three things
# that must all hold:
#
#   1. how the staves hang together: every system is one pair joined all the way along, and
#      nothing joins one pair to the next;
#   2. no words to sing: next to nothing is printed between the two staves of a pair or
#      between one pair and the next (chord names, "mp", "rit." and the like do not count);
#   3. notes that singers on two staves cannot be: either three or more notes struck together
#      on one staff, again and again (two singers share a staff, so a hymn shows two), or one
#      staff that is a single line of notes running over two octaves or more (no voice does).
#
# On the hymn pages this was tried on, two notes together are the rule in both staves (65 to
# 87 in 100 moments), three never occur, and the words stand between the staves so the
# barlines stop there. On the piano piece it was made for, three or more together make up 3 in
# 10 moments of the upper staff, and the lower staff is one line over nearly three octaves.
# Whenever one of the three is missing the page stays what it was: a hymn.

# Words to sing found between two staves: up to this many are taken for stray print ("dolce", "8va")
# or for notes the text reader took for letters. A line of verse has more.
STRAY_WORDS = 3
# A staff must show at least this many moments (notes struck together) before it is judged.
ENOUGH_MOMENTS = 12
# Three or more notes together: this share of a staff's moments, and at least this many times.
THICK_SHARE = 0.1
THICK_TIMES = 6
# One line of notes: this share of a staff's moments is a single note, over this many semitones.
ALONE_SHARE = 0.8
WIDE_RANGE = 24


def joined_in_pairs(joins: list[list[float]]) -> bool:
    """True when every system of the page is two staves whose barlines run through both."""
    if not joins or len(joins) % 2 == 0:
        return False  # an odd number of staves cannot be pairs
    inside, between = joins[0::2], joins[1::2]
    return all(_through(places) for places in inside) and not any(between)


def _for_keys(staff: dict) -> bool:
    """Do the notes of one staff look played rather than sung?

    staff is {"together": [how many different notes start at each moment], "low": lowest note,
    "high": highest note} with notes as MIDI numbers."""
    together = staff.get("together") or []
    if len(together) < ENOUGH_MOMENTS:
        return False
    thick = sum(1 for count in together if count >= 3)
    if thick >= THICK_TIMES and thick >= THICK_SHARE * len(together):
        return True
    alone = sum(1 for count in together if count == 1)
    return alone >= ALONE_SHARE * len(together) and staff.get("high", 0) - staff.get("low", 0) >= WIDE_RANGE


# Two hands that go their own ways: of all the moments a note starts on either staff, no more than
# this share starts on both. And a staff that is one line of notes: this share of its moments.
OWN_WAYS = 0.6
ONE_LINE = 0.95


def _own_ways(upper: dict, lower: dict) -> bool:
    """Do the two staves move in rhythms of their own? Four voices on two staves sing nearly every
    note together; two hands seldom do (one keeps a pattern going while the other plays the tune
    or waits). False when the moments are not known or too few to tell."""
    first, second = set(map(tuple, upper.get("moments") or [])), set(map(tuple, lower.get("moments") or []))
    if min(len(first), len(second)) < ENOUGH_MOMENTS:
        return False
    return len(first & second) <= OWN_WAYS * len(first | second)


def _one_line(staff: dict) -> bool:
    together = staff.get("together") or []
    return len(together) >= ENOUGH_MOMENTS and sum(1 for count in together if count == 1) >= ONE_LINE * len(together)


def piano_solo(joins: list[list[float]] | None, words: int | None, staves: list[dict]) -> bool:
    """Is this page a piano piece with no singers? False whenever that is not clear.

    joins: as for systems_of. words: the most words to sing that stand between two staves (None
    when that could not be found out). staves: what the notes of each staff of the reading
    look like (see _for_keys), top staff first."""
    if not joins or words is None or not joined_in_pairs(joins):
        return False
    if words > STRAY_WORDS:
        return False
    if len(staves) != 2:
        return False
    if any(_for_keys(staff) for staff in staves):
        return True
    # A piece whose notes are plain (a tune over single bass notes: no thick chords, no wide line)
    # is still no hymn when the two staves go their own ways and one of them is a single line: in a
    # hymn on two staves each staff holds two voices, and all four move together. (A piano piece
    # from a PDF, Dec 2026: its simpler pages were read as four voices.)
    return _own_ways(staves[0], staves[1]) and any(_one_line(staff) for staff in staves)
