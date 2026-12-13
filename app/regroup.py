"""Put staves back into pairs when the engine grouped a hymn page wrongly.

A four-part hymn is printed as systems of two staves. On some photos the engine
ties three staves together instead, so six staves become two systems of three:
the page then comes out with six voices and too few measures. That mistake shows
itself, because a "voice" then jumps between the treble and the bass clef from
one system to the next, which a real three-staff score does not do.
"""
from __future__ import annotations

import warnings

import music21 as m21


def _parts(path: str) -> list[m21.stream.Part]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # No parsed copy in the temp folder: the user's score must not stay on this machine.
        reader = m21.converter.Converter()
        reader.parseFile(path, forceSource=True, storePickle=False)
        return list(reader.stream.parts)


def _clef_signs(part: m21.stream.Part) -> list[str]:
    return [clef.sign for clef in part.recurse().getElementsByClass(m21.clef.Clef) if clef.sign in ("G", "F")]


def misgrouped(musicxml_path: str) -> bool:
    """True when the staves were tied together in odd numbers and a staff changes clef between systems."""
    try:
        # A staff with nothing but rests is no singer's: a stray one the engine found (seen: the staves of
        # the back of the page showing through the paper) must not make a hymn page look tied in threes,
        # which only costs a second reading that is then thrown away.
        parts = [part for part in _parts(musicxml_path) if part.recurse().notes]
    except Exception:
        return False
    if len(parts) < 3 or len(parts) % 2 == 0:
        return False
    return any(len(set(_clef_signs(part))) > 1 for part in parts)


def well_grouped(musicxml_path: str) -> bool:
    """True for a plain two-staff page: treble above bass, neither changing clef."""
    try:
        parts = _parts(musicxml_path)
    except Exception:
        return False
    return len(parts) == 2 and [set(_clef_signs(part)) for part in parts] == [{"G"}, {"F"}]
