"""Find the sung words in the photo and hang them on the melody notes.

The recognition engine reads notes only. A separate text reader finds the words
and where they are in the photo; the engine notes where each note is in the
photo. Lining the two up puts every syllable under (or very near) its note.
Nothing here may break an analysis: on any trouble the song simply has no words.
"""
from __future__ import annotations

import math
import re
from statistics import mean, median

_NOTE = re.compile(r"<note\b.*?</note>", re.S)
_POSITION = re.compile(r"<!--\s*imgpos:\s*(-?\d+),\s*(-?\d+)\s*-->")
_MEASURE = re.compile(r'<measure\b[^>]*\bnumber="([^"]+)"[^>]*>(.*?)</measure>', re.S)
_VOICE = re.compile(r"<voice>(\d+)</voice>")
_STAFF = re.compile(r"<staff>(\d+)</staff>")
_VERSE_NUMBER = re.compile(r"^([1-9])[.,:)]?$")
_BARE_CHORD = re.compile(r"^[A-G][#b♭♯]?(m|maj|min|dim|sus|aug|M)?\d*([/I][A-G][#b♭♯]?)?\.?$")
_CHORD = re.compile(r"^[(（][A-G][#b♭♯]?[A-Za-z0-9#♭♯/+()（）-]*[)）]$|^[(（]\d+[)）]$")
MIN_SCORE = 0.6


_STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _midi(note: str) -> int | None:
    step = re.search(r"<step>([A-G])</step>", note)
    octave = re.search(r"<octave>(-?\d+)</octave>", note)
    alter = re.search(r"<alter>(-?\d+)", note)
    if not step or not octave:
        return None
    return 12 * (int(octave.group(1)) + 1) + _STEPS[step.group(1)] + (int(alter.group(1)) if alter else 0)


_PART_BODY = re.compile(r"<part\s[^>]*>(.*?)</part>", re.S)


def note_positions(musicxml: str, parts_as_staves: bool = False) -> list[dict]:
    """Where each note sits in the photo: measure number, staff, x and y in pixels.

    `parts_as_staves`: every part of the file is one staff of the page, top to bottom (a hymnal
    page reader.py grouped itself writes each sung staff as a part of its own): the first part's
    notes are staff 1, the next part's staff 2, and so on."""
    if parts_as_staves:
        bodies = _PART_BODY.findall(musicxml)
        if len(bodies) > 1:
            found = []
            for index, body in enumerate(bodies):
                for note in note_positions(f"<part id='x'>{body}</part>"):
                    found.append({**note, "staff": note["staff"] + index})
            return found
    found = []
    for number, body in _MEASURE.findall(musicxml):
        for match in _NOTE.finditer(body):
            position = _POSITION.search(match.group(0))
            if position is None or "<rest" in match.group(0):
                continue
            staff = _STAFF.search(match.group(0))
            try:
                measure = int(number)
            except ValueError:
                continue
            found.append({"measure": measure, "staff": int(staff.group(1)) if staff else 1,
                          "x": int(position.group(1)), "y": int(position.group(2)),
                          "midi": _midi(match.group(0)),
                          "voice": int(voice.group(1)) if (voice := _VOICE.search(match.group(0))) else 1})
    return found


def _systems(notes: list[dict]) -> list[dict]:
    """Group measures into the lines of music on the page (left to right, then down)."""
    by_measure: dict[int, list[dict]] = {}
    for note in notes:
        by_measure.setdefault(note["measure"], []).append(note)
    systems: list[dict] = []
    last = None
    for number in sorted(by_measure):
        group = by_measure[number]
        left, right = min(n["x"] for n in group), max(n["x"] for n in group)
        upper = [n["y"] for n in group if n["staff"] == 1] or [n["y"] for n in group]
        lower = [n["y"] for n in group if n["staff"] != 1]
        height = mean(upper)
        # A new line starts back at the left AND lower down; the engine sometimes reports
        # two measures on top of each other, which is still the same line.
        drop = 0.5 * (mean(lower) - height) if lower else 100
        if last is None or (left < last["right"] - 20 and height - last["height"] > max(40, drop)):
            systems.append({"measures": []})
        last = {"number": number, "left": left, "right": right, "notes": group, "height": height}
        systems[-1]["measures"].append(last)
    for system in systems:
        every = [n for m in system["measures"] for n in m["notes"]]
        upper = [n for n in every if n["staff"] == 1] or every
        lower = [n for n in every if n["staff"] != 1]
        system["x0"] = mean(n["x"] for n in every)
        system["top"] = mean(n["y"] for n in upper)
        system["bottom"] = mean(n["y"] for n in lower) if lower else None
        system["upper"] = upper
    return systems


def _slope(systems: list[dict]) -> float:
    """How much the photo is tilted, from the melody notes of every line together."""
    xs, ys = [], []
    for system in systems:
        cx = mean(n["x"] for n in system["upper"])
        cy = mean(n["y"] for n in system["upper"])
        xs += [n["x"] - cx for n in system["upper"]]
        ys += [n["y"] - cy for n in system["upper"]]
    spread = sum(x * x for x in xs)
    slope = sum(x * y for x, y in zip(xs, ys)) / spread if spread else 0.0
    return max(-0.2, min(0.2, slope))


_HELD_LINE = re.compile(r"[_\u2012-\u2015\uff3f]+$")


def _hangul(ch: str) -> bool:
    return "\uac00" <= ch <= "\ud7a3"


def _tokens(text: str, left: float, right: float, places: list | None = None, height: float | None = None) -> list[dict]:
    """Split one read line into syllables, each with its horizontal position.

    `height` is how tall the line is, when known (the reader's box: about 1.4 times its letters).
    Two Korean syllables seen closer together than two printed ones can stand are one sign that
    the reader took for two ("뚫등" for "뚫", 0.3 of the height apart); the first is kept. Printed
    syllables stand 0.55 to 0.7 of that height apart, in narrow print down to 0.5, so "closer"
    is less than 0.4 of the height, and, where the line itself shows how far apart its syllables
    stand (three pairs or more), also less than 0.6 of that.

    `places` is where the text reader saw each letter of the line (see _letter_places), one
    entry for every character of `text`. Without it the line's width is shared out evenly
    among its characters, which is only rough: letters, spaces and hyphens are not equally
    wide in print, and the reader leaves spaces out or puts them in."""
    tokens = []
    length = max(1, len(text))
    if places is not None and len(places) != len(text):
        places = None

    def seen(first: int, last: int) -> float | None:
        """The middle of the characters first..last of the line, when the reader saw them: of its
        letters only, as a syllable is centred under its note without its hyphen or full stop."""
        if not places:
            return None
        found = [x for x, ch in zip(places[first:last + 1], text[first:last + 1]) if x is not None and ch.isalnum()]
        return (found[0] + found[-1]) / 2 if found else None
    pairs = [b - a for (a, one), (b, two) in zip(zip(places, text), zip(places[1:], text[1:]))
             if a is not None and b is not None and _hangul(one) and _hangul(two)] if places else []
    twice = min(0.4 * height, 0.6 * median(pairs) if len(pairs) >= 3 else float("inf")) if height else 0.0
    for match in re.finditer(r"\S+", text):
        word = match.group(0)
        if any(_hangul(ch) for ch in word):
            # Korean is sung one written syllable to a note, and is printed (and read)
            # with the words run together: every syllable block is its own token.
            number = re.match(r"^([1-9])[.,:)]", word)
            if number and not tokens:
                tokens.append({"text": number.group(0), "x": left + (right - left) * (match.start() + 1) / length})
            for index, ch in enumerate(word):
                if number and index < number.end():
                    continue
                if _hangul(ch):
                    x = seen(match.start() + index, match.start() + index)
                    if x is not None and tokens and tokens[-1].get("seen") and 0 <= x - tokens[-1]["x"] < twice:
                        continue  # two syllables where there is room for one: one sign read twice ("뚫등" for "뚫")
                    tokens.append({"text": ch, "x": left + (right - left) * (match.start() + index + 0.5) / length
                                   if x is None else x, **({"seen": True} if x is not None else {})})
                elif tokens and ch in ",.!?" and _hangul(tokens[-1]["text"][0]):
                    tokens[-1]["text"] += ch
            continue
        if word == "0":
            word = "O"  # "O tidings": the reader takes the letter for a zero
        if _CHORD.match(word):
            continue  # a chord name for the guitarist, not a word to sing
        start = match.start()
        pieces = re.findall(r"[^-]+-?|-", word)
        offset = 0
        for piece in pieces:
            middle = start + offset + len(piece) / 2
            x = seen(start + offset, start + offset + len(piece) - 1)
            begin = start + offset
            offset += len(piece)
            if not any(ch.isalpha() for ch in piece) and piece != "-" and not _VERSE_NUMBER.match(piece):
                continue  # dots leading the eye along, stray marks, page numbers
            if piece == "-":
                if tokens and not tokens[-1]["text"].endswith("-"):
                    tokens[-1]["text"] += "-"
                continue
            piece = re.sub(r"[.·]+(-?)$", r"\1", piece) if piece.endswith(("..", ".-", "·", "·-")) else piece
            # The line drawn after a word that is held on ("place.___", "you.—") is no letter of it.
            piece = _HELD_LINE.sub("", piece) or piece
            # A long syllable also says where its first and last letters stand: one held over several
            # notes is printed from its note on to the right, and its middle is then nowhere near the note.
            letters = [at for at, ch in enumerate(piece) if ch.isalnum()]
            first, last = (begin + letters[0], begin + letters[-1]) if letters else (begin, begin)
            ends = [seen(at, at) if places else left + (right - left) * (at + 0.5) / length for at in (first, last)]
            tokens.append({"text": piece, "x": left + (right - left) * middle / length if x is None else x,
                           **({"from": ends[0], "to": ends[1]} if None not in ends and ends[1] > ends[0] else {})})
    return tokens


def find_title(items: list[dict], first_staff_y: float, music: tuple[float, float] | None = None) -> str:
    """The title of a hymn page: the biggest row of words above the first line of music (see _title)."""
    return _title(items, first_staff_y, music)


# Lines above the music that say who wrote or arranged the piece, who owns it, for which voices it
# is set or where it was printed. They are never the title, however big ("LLOYD LARSON" in capitals,
# "Words and Music by ...", "윤창호 편곡", "for S.A.B. voices with Piano", "(c) 2003 ...").
_CREDIT = re.compile(
    # Korean credit words count where they stand apart ("윤창호 편곡", "작사:"), not inside a word of
    # the title ("시작 사랑"); "역사" alone is an everyday word of titles ("성령의 역사").
    r"(?<![가-힣])(?:작\s*사|작\s*곡|편\s*곡|번\s*안|번\s*역|개\s*사)|(?:작\s*사|작\s*곡|편\s*곡|번\s*안|번\s*역|개\s*사)(?![가-힣])"
    r"|역\s*사\s*[:/]|곡\s*[:/]|사\s*[:/]|피아노\s*반주|[혼여남]성\s*\d?\s*부|헌정|민요|외국\s*곡"
    r"|\b(?:words|music|lyrics|text)\s*(?:and\s+music\s*)?(?:by\b|:)|\bwords\s+and\s+music\b"
    r"|\b(?:arr|arranged|arrangement|composed|composer|orchestrated|harmoni[sz](?:ed|ation)|translat(?:ed|ion)|"
    r"adapted|copyright|rights\s+reserved|ccli|licen[cs]ed|public\s+domain|accompanied|accompaniment)\b"
    r"|\b(?:dedicated|commissioned|traditional|anonymous)\b|\btrad\.|\bin\s+(?:loving\s+)?memory\b|\bbased\s+on\b"
    r"|\bfolk\s+(?:song|melody|tune)\b|\bmelody\s*(?:by\b|:)"
    r"|\btune\s*:|\bfor\s.*\b(?:voices?|choir|chorus|piano|organ)\b|\bwith\s+piano\b"
    r"|[©℗]|\([cC]\)|\b(?:19|20)\d\d\b", re.I)
# For which voices: "S.A.B.", "SATB" (in capitals only: "Sa" may be a word).
_VOICING = re.compile(r"\bS\.\s*A\.|\b(?:SATB|SAB|SSA|SSAA|TTB|TTBB)\b"
                      r"|^\s*(?:by|BY)\s")  # "by Lloyd Larson"; a title may begin "By the Waters ..."
# A date or a file number ("261129", "2026.12.10"): what a page was printed or saved with.
_DATE = re.compile(r"\d{6,}|\d{2,4}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{1,4}")
# The number a piece has in its book or cantata, before the title ("8. 주 예수 나셨다", "No. 12 ...",
# "27장 빛나고 높은 보좌와", "27 빛나고 ...").
_NUMBER_BEFORE = re.compile(r"^\s*(?:no\.?\s*|#\s*)?\d{1,3}[A-Da-d]?(?:\s*[.)]|\s*장|\s+(?=[가-힣]))\s*(?=\S)", re.I)


# Which version of the piece a page is ("(piano solo ver)", "- 피아노 반주 버전 -"): never the title itself.
_VERSION_WORDS = (r"(?:piano|organ|guitar|solo|duet|inst(?:rumental)?|acc(?:ompaniment)?|mr|vocal|choir|"
                  r"ver(?:sion)?|edition|arr(?:angement)?|피아노|오르간|솔로|반주|버전|합창|독창|중창)")
_VERSION_NOTE = re.compile(rf"\s*[(\[（]\s*[^()\[\]（）]*?(?<![A-Za-z]){_VERSION_WORDS}(?![A-Za-z])[^()\[\]（）]*[)\]）]\s*$", re.I)
_VERSION_ONLY = re.compile(rf"^[\s\-–—~(\[（]*(?:(?<![A-Za-z]){_VERSION_WORDS}(?![A-Za-z])[\s.\-–—~]*)+[)\]）]?[\s\-–—~]*$", re.I)


_VERSION_TAIL = re.compile(rf"(?<=\S)\s+[-–—~]?\s*(?:(?<![A-Za-z]){_VERSION_WORDS}(?![A-Za-z])[\s.]*){{2,}}[-–—~]?\s*$", re.I)


def _without_version(text: str) -> str:
    """The title without a note of which version it is: "널(piano solo ver)" and "널 piano solo ver" are "널"."""
    return _VERSION_TAIL.sub("", _VERSION_NOTE.sub("", text)).strip()


def _credit(text: str) -> bool:
    return bool(_CREDIT.search(text) or _VOICING.search(text) or _DATE.search(text))


def _height(item: dict) -> float:
    return item.get("height", item["bottom"] - item["top"])


def _title(items: list[dict], first_staff_y: float, music: tuple[float, float] | None = None) -> str:
    """The title of a page: the biggest row of words above the first staff.

    Big letters are often read in pieces ("기" and "쁜소식"), so the pieces of one row are put
    together first. Never a title: speed and expression marks, a line that says who wrote,
    arranged or owns the piece or for which voices it is (_CREDIT), a date, and a row that
    stands wholly right of the middle of the music (where the composer is printed). On a page
    sung in Korean a row without Korean is taken only when it is centred over the music and
    no row with Korean is there, or it is plainly bigger than every row with Korean: such a row
    is the composer's name more often than not.
    The number of the piece in its book is not part of its title ("8. 주 예수 나셨다").
    Of rows of about the same size the upper one is the title, the lower one its subtitle.
    """
    above = [item for item in items if item["bottom"] < first_staff_y and item["score"] >= MIN_SCORE
             and not _marking(item["text"]) and _printed_speed(item["text"]) is None]
    middle_of = lambda item: item.get("y", (item["top"] + item["bottom"]) / 2)  # noqa: E731
    above.sort(key=middle_of)
    rows: list[list[dict]] = []
    for item in above:
        if rows and middle_of(item) - middle_of(rows[-1][-1]) < 0.4 * _height(item):
            rows[-1].append(item)
        else:
            rows.append([item])
    korean = sum(_hangul(ch) for item in items if item["score"] >= MIN_SCORE for ch in item["text"]) >= 6
    groups: list[list[dict]] = []
    for row in rows:
        row.sort(key=lambda item: item["left"])
        for position, item in enumerate(row):
            before = row[position - 1] if position else None
            # Pieces of one title stand close together; a page number in the corner does not.
            if before is not None and item["left"] - before["right"] < 1.5 * _height(item):
                groups[-1].append(item)
            else:
                groups.append([item])
    known = music is not None  # where the staves reach; otherwise guessed from the words above them
    if music is None and above:
        music = (min(item["left"] for item in above), max(item["right"] for item in above))
    middle = (music[0] + music[1]) / 2 if music else None
    span = music[1] - music[0] if music else 0.0
    found = []
    for row in groups:
        text = row[0]["text"].strip()
        for before, item in zip(row, row[1:]):
            near = item["left"] - before["right"] < 0.5 * _height(item)
            text += ("" if near else " ") + item["text"].strip()
        whole = _NUMBER_BEFORE.sub("", text).strip()
        text = _without_version(whole)
        if not text or _VERSION_ONLY.match(text):
            continue
        # A title of a letter or two is not sure enough to drop what stands with it: "널 (piano solo ver)".
        if text != whole and sum(ch.isalpha() for ch in text) <= 2:
            text = re.sub(r"\s*([(\[（])", r" \1", whole, count=1).strip()
        hangul = sum(_hangul(ch) for ch in text)
        given = all(item.get("given") for item in row)
        # Words that came with the page as text are exact: there a title of one or two Korean syllables
        # ("널", "편 지") is believed.
        if sum(ch.isalpha() for ch in text) < 4 and not (given and hangul >= 1):
            continue
        if _credit(text):
            continue
        left, right = row[0]["left"], max(item["right"] for item in row)
        if middle is not None and (left > middle or (known and right < middle - 0.05 * span)):
            # Wholly on the right: who wrote or arranged it. Wholly on the left: how fast, who wrote
            # the words. A title stands over the middle, give or take ("편 지" a little to its left).
            continue
        if korean and not hangul and (middle is None or abs((left + right) / 2 - middle) > 0.1 * span):
            continue
        found.append((text, max(_height(item) for item in row), min(item["top"] for item in row), bool(hangul)))
    if korean and any(f[3] for f in found):
        # (A row without Korean that is plainly the biggest of all, over the middle, is the title all
        # the same: "Flower Dance" in large letters with "고급 버전" small under it.)
        biggest = max(f[1] for f in found if f[3])
        found = [f for f in found if f[3] or f[1] >= 1.3 * biggest]
    if not found:
        return ""
    tallest = max(f[1] for f in found)
    best = min((f for f in found if f[1] >= 0.9 * tallest), key=lambda f: f[2])[0]
    words = best.split()
    if len(words) >= 2 and all(len(word) == 1 and _hangul(word) for word in words):
        best = "".join(words)  # spaced out for looks: "편 지" is "편지"
    letters = [ch for ch in best if ch.isalpha()]
    if best.isascii() and (sum(ch.isupper() for ch in letters) > len(letters) / 2 or best.islower()):
        # Printed in capitals (often read as "GoD REST YOu"): every word gets its capital, "Lord's"
        # keeps its small s. A title printed in small letters with capitals keeps them ("Low in the Grave").
        best = re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda word: word[0][0].upper() + word[0][1:].lower(), best)
    return best


# The speed as it is printed: a note, "=", and a number ("q = 118": in a PDF the note of a music
# font comes as a letter; a text reader gives "♩=96", "J = 72" or loses the note altogether).
_SPEED = re.compile(r"[=≈]\s*(?:c(?:irc)?a?\.?\s*)?(\d{2,3})(?!\d)")
# How many quarter notes the note before the "=" is worth. The last ones are the same notes
# in the fonts notation programs use today (which have their own places for every sign).
_BEATS = {"q": 1, "h": 2, "e": 0.5, "w": 4, "x": 0.25, "s": 0.25, "J": 1, "j": 1, "♩": 1, "♪": 0.5,
          "\U0001d15d": 4, "\U0001d15e": 2, "\U0001d15f": 1, "\U0001d160": 0.5, "\U0001d161": 0.25,
          "\ueca2": 4, "\ueca3": 2, "\ueca4": 2, "\ueca5": 1, "\ueca6": 1, "\ueca7": 0.5, "\ueca8": 0.5,
          "\ueca9": 0.25, "\uecaa": 0.25, "\ue1d2": 4, "\ue1d3": 2, "\ue1d4": 2, "\ue1d5": 1, "\ue1d6": 1,
          "\ue1d7": 0.5, "\ue1d8": 0.5, "\ue1d9": 0.25, "\ue1da": 0.25}
_DOTS = ".·\uecb7\ue1e7\U0001d16d"
_BEAT = re.compile(r"(?:^|[^A-Za-z])([" + "".join(_BEATS) + r"])\s*([" + _DOTS + r"]?)\s*$")
# Speeds told in words, with the value usually taken for each. Only a second choice.
_SPEED_WORDS = {"grave": 40, "largo": 50, "lento": 54, "larghetto": 60, "adagio": 66, "adagietto": 72,
                "andante": 76, "andantino": 84, "moderato": 100, "allegretto": 112, "allegro": 126,
                "vivace": 152, "presto": 176, "prestissimo": 200}
MIN_SPEED, MAX_SPEED = 30, 240


def _printed_speed(text: str) -> int | None:
    """The speed a piece of text states, in quarter notes a minute; None when it states none."""
    found = _SPEED.search(text)
    if not found or not MIN_SPEED <= int(found.group(1)) <= MAX_SPEED:
        return None
    speed = float(found.group(1))
    beat = _BEAT.search(text[:found.start()])
    if beat:
        # "h = 60" is sixty half notes a minute; the app counts quarter notes. A dot makes the note half as long again.
        speed *= _BEATS[beat.group(1)] * (1.5 if beat.group(2) else 1)
    return int(max(MIN_SPEED, min(MAX_SPEED, round(speed))))


def _with_note(item: dict, items: list[dict]) -> str:
    """The text of a speed that starts at its "=" ("= 60"), with the note that stands before it.

    Some programs write the note in a music font and the number in a font for words, and a
    text reader may give the two apart as well. Without its note, a speed in half notes or in
    dotted quarters would be taken for one in quarter notes. Looked for: one or two pieces
    (a note, then its dot) that end just left of the "=" on the same line, each a single sign
    or letter, or one with its dot.
    """
    text, left = item["text"].strip(), item["left"]
    if not text.startswith(("=", "≈")):
        return text
    height = item["bottom"] - item["top"]
    middle = (item["top"] + item["bottom"]) / 2
    taken = [id(item)]
    for step in range(2):
        best = None
        for other in items:
            short = other["text"].replace(" ", "")
            if id(other) in taken or not 1 <= len(short) <= 2 or any(ch.isdigit() for ch in short) \
                    or (len(short) == 2 and short.isalpha()):
                continue
            tall = max(height, other["bottom"] - other["top"])
            gap = left - other["right"]
            if other["left"] >= left or not -0.75 * tall <= gap <= 1.5 * tall \
                    or abs((other["top"] + other["bottom"]) / 2 - middle) > 0.75 * tall:
                continue
            if best is None or other["left"] > best["left"]:
                best = other
        if best is None:
            break
        taken.append(id(best))
        text = best["text"].strip() + ("" if step else " ") + text
        left = best["left"]
    return text


# Words that may stand before the word for the speed ("Molto allegro", "Tempo adagio").
_BEFORE_SPEED_WORD = {"tempo", "molto", "poco", "un", "più", "piu", "assai"}


def _speed_word(text: str) -> int | None:
    """The speed a marking such as "Andante" or "Allegro moderato" stands for; None for any other text.

    "grave", "largo", "lento" and "allegro" are everyday words in Spanish, Italian, Portuguese
    and French, and stand in English hymn titles too ("Low in the Grave He Lay"). A marking
    is short and begins with the word; running text is not a marking.
    """
    words = re.findall(r"[^\W\d_]+", text.lower())
    while words and words[0] in _BEFORE_SPEED_WORD:
        words = words[1:]
    if not words or len(re.findall(r"[^\W\d_]+", text)) > 3:
        return None
    return _SPEED_WORDS.get(words[0])


def find_tempo(items: list[dict], first_staff_y: float, space: float | None = None,
               middle: float | None = None) -> int | None:
    """The speed printed above the first line of music, in quarter notes a minute; None when none is.

    A speed printed further down belongs to a later place in the piece and is not the speed
    the piece starts with. A word such as "Andante" is used only when no number is printed,
    and only where a marking stands: close above the first staff, in the left half of the
    page, and not as the title (the tallest text up there). `space` is the distance between
    two lines of a staff and `middle` the middle of the page from left to right, when they
    are known; without them the height of the text itself is the measure.
    """
    above = sorted((item for item in items if item.get("score", 1) >= MIN_SCORE
                    and item.get("y", (item["top"] + item["bottom"]) / 2) < first_staff_y),
                   key=lambda item: (item["top"], item["left"]))
    for item in above:
        speed = _printed_speed(_with_note(item, above))
        if speed is not None:
            return speed
    heights = sorted((item["bottom"] - item["top"] for item in above if any(ch.isalpha() for ch in item["text"])), reverse=True)
    for item in above:
        if item.get("score", 1) < 0.8 or _speed_word(item["text"]) is None:
            continue
        height = item["bottom"] - item["top"]
        if len(heights) > 1 and height >= heights[0] and height > 1.2 * heights[1]:
            continue  # the title of the piece
        if first_staff_y - item["bottom"] > (6 * space if space else 4 * height):
            continue  # far above the music: a line of the title or of the credits
        if middle is not None and item["left"] > middle:
            continue
        return _speed_word(item["text"])
    return None


def _set_tempo(song: dict, items: list[dict], first_staff_y: float, space: float | None = None,
               middle: float | None = None) -> None:
    try:
        speed = find_tempo(items, first_staff_y, space, middle)
    except Exception:
        return
    if speed:
        song["tempo"] = speed
        song["tempoKnown"] = True


def _line(curve: list[list[float]], which: int, x: float) -> float:
    """The height of a staff's top (which 1) or bottom line (2) at x, from its noted curve."""
    if x <= curve[0][0]:
        return curve[0][which]
    for before, after in zip(curve, curve[1:]):
        if x <= after[0]:
            share = (x - before[0]) / (after[0] - before[0]) if after[0] > before[0] else 0.0
            return before[which] + share * (after[which] - before[which])
    return curve[-1][which]


def _bent(curve: list[list[float]]) -> bool:
    """Does this staff bend (a page of an open book, towards the fold)? Its bottom line then
    leaves the straight line between its ends by a good part of the staff's height."""
    (x0, top, y0), (x1, _, y1) = curve[0], curve[-1]
    if x1 - x0 < 50:
        return False
    off = max(abs(y - (y0 + (x - x0) / (x1 - x0) * (y1 - y0))) for x, _, y in curve)
    return off > 0.25 * abs(y0 - top)


def _bend_of(system: dict, staves: list[dict] | None):
    """How the words of a line of music are set straight on a bent page: a function (x, y) → y as
    it would stand at the middle of the line, or None when the page lies flat (or nothing was noted).
    Just under a staff the words bend as its bottom line does, just over the next as its top line."""
    curves = [staff.get("curve") for staff in staves or []]
    if not curves or not all(curve and len(curve) >= 3 for curve in curves):
        return None
    at = system["x0"]
    middle = lambda curve: (_line(curve, 1, at) + _line(curve, 2, at)) / 2
    index = min(range(len(curves)), key=lambda i: abs(middle(curves[i]) - system["top"]))
    upper = curves[index]
    lower = curves[index + 1] if index + 1 < len(curves) else None
    if not _bent(upper) and not (lower and _bent(lower)):
        return None

    def straight(x: float, y: float) -> float:
        over, off = _line(upper, 2, x), _line(upper, 2, x) - _line(upper, 2, at)
        if lower is None:
            return y - off
        under, off_under = _line(lower, 1, x), _line(lower, 1, x) - _line(lower, 1, at)
        share = min(1.0, max(0.0, (y - over) / (under - over))) if under > over else 0.0
        return y - ((1 - share) * off + share * off_under)

    return straight


def add_lyrics(song: dict, musicxml: str, items: list[dict], layout: dict | None = None,
               parts_as_staves: bool = False, staves: list[dict] | None = None) -> dict:
    """`items` are read lines: text, score, left/right/top/bottom, middle `y`, true `height`
    and `slope` (tilt of the line, None for very short ones), all in photo pixels.
    `layout` is given for a choir page with piano only: where its staves lie (see reader.py).
    `parts_as_staves`: the parts of the file are the staves of the page, top to bottom (a hymnal
    page reader.py grouped itself; see note_positions): the words between the upper and the lower
    staff of a system are then looked for there, under the upper one."""
    # Lines read only to find the title by (see korean_title_lines) are never words to sing.
    every = items or []
    items = [item for item in every if not item.get("title_only")]
    if layout and song.get("layout") == "choir":
        return _add_choir_lyrics(song, musicxml, items, layout, every)
    notes = note_positions(musicxml, parts_as_staves)
    if not notes or not items or not song.get("parts"):
        return song
    systems = _systems(notes)
    melody = song["parts"][0]["notes"]
    melody_by_measure: dict[int, list[dict]] = {}
    for note in melody:
        melody_by_measure.setdefault(note["measure"], []).append(note)

    xs = [note["x"] for note in notes]
    title = find_title(every, min(s["top"] for s in systems) - 20, (min(xs), max(xs)))
    if title and not song.get("title"):
        song["title"] = title
    _set_tempo(song, items, min(s["top"] for s in systems) - 20, middle=(min(xs) + max(xs)) / 2)
    # The printed speed is found now; it is not a word to sing wherever it stands.
    items = [item for item in items if _printed_speed(item["text"]) is None]
    if song.get("layout") == "piano":
        # Nothing is sung in a piano piece: its title and speed are all the words give. What the
        # reader takes for letters between the staves would only be nonsense under the notes.
        return song

    time = song.get("time") or {}
    measure_length = (time.get("beats") or 4) * 4 / (time.get("beatType") or 4)
    page_slope = _text_slope(items) if _text_slope(items) is not None else _slope(systems)

    # Words the reader was sure of anywhere on the page: a shaky reading that is nearly
    # one of them ("nihtl" beside two clear "night!") is taken to be that word.
    sure_words = {t["text"] for item in items if item["score"] >= 0.95
                  for t in _tokens(item["text"], item["left"], item["right"]) if len(t["text"]) >= 4}

    verses_used = 0
    deepest = 0.0
    waiting: list[tuple] = []
    for index, system in enumerate(systems):
        if system["bottom"] is not None:
            gap = system["bottom"] - system["top"]
            low, high = system["top"] + 0.12 * gap, system["bottom"] - 0.12 * gap
        else:
            apart = [b["top"] - a["top"] for a, b in zip(systems, systems[1:])]
            following = systems[index + 1]["top"] if index + 1 < len(systems) else system["top"] + (median(apart) if apart else 400)
            low, high = system["top"] + 15, following - 30

        music_left, music_right = system["measures"][0]["left"], system["measures"][-1]["right"]
        margin = 0.15 * max(music_right - music_left, 200)
        reach_left, reach_right = music_left - margin, music_right + margin

        # A bent page: every piece is first set where it would stand at the middle of the line,
        # along the bend of the staves; what tilt is left is small and looked for around nought.
        straight = _bend_of(system, staves)
        tilt = 0.0 if straight else page_slope

        def leaning(item: dict) -> float:
            # How words lean where this piece stands: as the page does, and on a bent page as the
            # staves do there (at the edge of an open book the end of a row falls away steeply).
            if not straight or item["right"] - item["left"] < 1:
                return page_slope
            y = item.get("y", (item["top"] + item["bottom"]) / 2)
            return (straight(item["left"], y) - straight(item["right"], y)) / (item["right"] - item["left"])

        def between(slope: float) -> list[dict]:
            # Slide every line along the tilt of the page to the middle of the system, so
            # the pieces of one row of words land on the same height. One tilt for all:
            # the tilt of a single short word is far too rough to trust.
            found = []
            for item in items:
                if item["score"] < MIN_SCORE:
                    continue
                if item.get("slope") is not None and abs(item["slope"] - leaning(item)) > 0.15:
                    continue  # written at another angle: a different sheet lying under the score
                if item["right"] < reach_left or item["left"] > reach_right:
                    continue  # beside the music: a note in the margin, the desk
                cx = (item["left"] + item["right"]) / 2
                y = item.get("y", (item["top"] + item["bottom"]) / 2)
                if straight:
                    y = straight(cx, y)
                y += slope * (system["x0"] - cx)
                if low < y < high:
                    found.append({**item, "y": y})
            return found

        lines = between(tilt)
        if not lines:
            continue
        step = 0.45 * median(line.get("height", line["bottom"] - line["top"]) for line in lines)

        def scatter(slope: float) -> float:
            # With the right tilt the rows of words fall apart cleanly: the heights within
            # a row nearly agree. Add up the small steps between neighbours.
            heights = sorted(line["y"] for line in between(slope))
            return sum(min(b - a, step) for a, b in zip(heights, heights[1:])) + 200 * abs(slope - tilt)

        best = min((tilt + 0.005 * k for k in range(-12, 13)), key=scatter)
        # What stands over the next line of music is found here too: how to sing it ("dim.", "mf",
        # "D.C. al fine") and who sings it ("Verse 3: Cantor/Choir"). None of it is sung.
        lines = [line for line in between(best) if not _direction(line["text"])]
        if not lines:
            continue
        shared, lines = _for_every_verse(lines, step)
        rows = _without_owner_lines(_rows(lines, step)) if lines else []
        if shared:
            # Hung on its own, as the one line it is: beside the verses it would be taken for one of them.
            verses_used = max(verses_used, _hang([shared], shared, system["measures"], melody_by_measure,
                                                 reach_left, reach_right, measure_length, sure_words))
        if not rows:
            continue
        lines = [line for row in rows for line in row]
        # Words belong right under their staff. How far down they go is learned from the
        # lines above; under the last line anything deeper is not part of the song.
        depths = [row[0]["y"] - system["top"] for row in rows]
        if index + 1 < len(systems):
            deepest = max(deepest, max(depths))
        elif system["bottom"] is None and deepest:
            rows = [row for row, depth in zip(rows, depths) if depth <= deepest + step]
            if not rows:
                continue
            lines = [line for row in rows for line in row]

        waiting.append((rows, system["measures"], reach_left, reach_right))
    # A book in two languages prints the verses twice, "1. 2. 3." and under them "1. 2. 3." again in
    # the other language: the first is the language of the book, and the only one sung here.
    languages = max((_languages(rows) for rows, *_ in waiting), default=1)
    for rows, measures, reach_left, reach_right in waiting:
        rows = _first_language(rows, languages)
        verses_used = max(verses_used, _hang(rows, [line for row in rows for line in row], measures, melody_by_measure,
                                             reach_left, reach_right, measure_length, sure_words))
    verses_used = _real_verses(melody, verses_used)
    if verses_used >= 2:
        _lone_line_first(melody)
        # Verses that each have their own music ("1. Let all the earth ..." over one line, "2. Know
        # that ..." over the next) are all verse 1 now: the song is then sung through once.
        verses_used = max((int(verse) for note in melody for verse in note.get("lyrics", {})), default=0)
    if verses_used:
        song["verses"] = verses_used
    return song


def _figures(rows: list[list[dict]]) -> list[int | None]:
    """The verse number each row of words begins with (None: it begins with a word)."""
    found = []
    for row in rows:
        first = min(row, key=lambda line: line["left"])
        tokens = _tokens(first["text"], first["left"], first["right"], first.get("places"), first.get("height"))
        numbered = _VERSE_NUMBER.match(tokens[0]["text"]) if tokens else None
        found.append(int(numbered.group(1)) if numbered else None)
    return found


def _languages(rows: list[list[dict]]) -> int:
    """In how many languages the verses under one line of music are printed: 2 when the figures
    run "1 2 3" and then "1 2 3" again. Every figure that was read must fit, both halves must
    have one, and the halves are as long as each other: a "4" read as "1" is not a second language."""
    figures = _figures(rows)
    for languages in (2, 3):
        each, rest = divmod(len(rows), languages)
        if rest or not each:
            continue
        fits = all(figure is None or figure == position % each + 1 for position, figure in enumerate(figures))
        if fits and all(any(f is not None for f in figures[k * each:(k + 1) * each]) for k in range(languages)):
            return languages
    return 1


def _first_language(rows: list[list[dict]], languages: int) -> list[list[dict]]:
    """The rows of the first language, on a page whose verses stand in `languages` of them. Words
    without figures (a refrain: one row in each language) are divided the same way."""
    if languages < 2 or len(rows) % languages:
        return rows
    figures = _figures(rows)
    if any(figure is not None for figure in figures) and _languages(rows) != languages:
        return rows  # numbered in its own way: left as it is
    return rows[:len(rows) // languages]


# The heading of a verse or refrain and who sings it: "Verse 3: Cantor/Choir", "Refrain:", "Cantor/All".
_SECTION = re.compile(r"^\s*(?:verses?|refrain|chorus|antiphon|response|descant)\s*\d*(?:\s*[-–,&]\s*\d+)*\s*[:.]", re.I)
# A longer heading that ends with who sings: "Alternate Verses for the Easter Vigil: Cantor/Choir".
_HEADING = re.compile(r"^\s*(?:(?:alternate|additional|optional|other)\s+)?(?:verses?|refrain|chorus|antiphon|response)\b[^:]{0,50}:"
                      r"\s*(?:cantor|choir|all|assembly|congregation|leader|soloist|men|women)(?:\s*[/&]\s*\w+)*\s*\.?\s*$", re.I)
_SINGERS = re.compile(r"^\s*(?:cantor|choir|all|assembly|congregation|leader|soloist|men|women)"
                      r"(?:\s*[/&]\s*(?:cantor|choir|all|assembly|congregation|leader|soloist|men|women))+\s*[:.]?\s*$", re.I)
# The names of the voices printed at a staff, and nothing else: "Soprano", "Alto/Contralto", "Tenor & Bass".
_VOICE_NAME = r"(?:sopran[oi]?|mezzo|alt[oi]?|contralt[oi]?|tenor(?:e|es)?|bar[ií]tono?|baritone|bass(?:es)?|bajo|bassi?)"
_VOICES = re.compile(rf"^\s*{_VOICE_NAME}(?:\s*[/&,]\s*{_VOICE_NAME})*\s*[:.]?\s*$", re.I)
# Where to go on: "D.C.", "D.S. al Coda", "D.C. al fine", "to Verses", "Fine".
_GO_ON = re.compile(r"^\s*(?:D\.?\s*[CS]\.?(?:\s*/?\s*al\b\W*\w*\W*)?|to\s+(?:verses?|refrain|coda)|fine)\s*[.:]?\s*$", re.I)
# The lines under the last line of music that say whose the song is.
_OWNER = re.compile(r"[©℗]|\([cC]\)|\b(?:19|20)\d\d\b|\brights\s+reserved\b|\bcopyright\b|\bpublished\s+by\b|\bbased\s+on\b"
                    r"|^\s*(?:text|words|music|tune|lyrics)\s*(?:and\s+music\s*)?:|\bused\s+(?:by|with)\s+permission\b", re.I)


# Words every verse sings, printed once beside the verses: "1-4. Hur-ry, the Lord is near;".
_EVERY_VERSE = re.compile(r"^\s*[1-9]\s*[-–,&]\s*[1-9]\s*[.:)]")


def _for_every_verse(lines: list[dict], step: float) -> tuple[list[dict], list[dict]]:
    """The words printed once for several verses ("1-4. Hur-ry, the Lord is near;" before a brace,
    and then a line for each verse), and the other lines. Such words stand half-way up the verses,
    level with one of them, and reach as far as the verses' own lines begin. Their figures are
    taken away (blanked, so every letter keeps its place)."""
    first = next((line for line in lines if _EVERY_VERSE.match(line["text"])), None)
    if first is None:
        return [], lines
    prefix = _EVERY_VERSE.match(first["text"]).end()
    plain = {**first, "text": " " * prefix + first["text"][prefix:]}
    level = lambda line: abs(line["y"] - first["y"]) < step
    limit = min((line["left"] for line in lines if not level(line) and line["left"] > first["right"]), default=float("inf"))
    shared = [plain] + [line for line in lines if line is not first and level(line)
                        and line["left"] >= first["right"] - step and line["right"] <= limit]
    taken = {id(line) for line in shared} | {id(first)}
    return shared, [line for line in lines if id(line) not in taken]


def _direction(text: str) -> bool:
    """Is this read line a direction of the page (how loud, who sings, where to go on) and no words to sing?"""
    if any(_hangul(ch) for ch in text):
        return False
    return bool(_marking(text) or _SECTION.match(text) or _HEADING.match(text) or _SINGERS.match(text) or _GO_ON.match(text) or _VOICES.match(text))


def _without_owner_lines(rows: list[list[dict]]) -> list[list[dict]]:
    """The rows of words down to the first one that says whose the song is ("Text: Based on Psalm
    100 ... © 1996", "Published by ... All rights reserved."): that row and everything under it is
    the small print at the foot of the song, not a verse."""
    for index, row in enumerate(rows):
        if any(_OWNER.search(line["text"]) for line in row):
            return rows[:index]
    return rows


def _lone_line_first(melody: list[dict]) -> None:
    """A measure with one line of words where the verses have several (a refrain after the verses:
    "Glo-" printed once, level with the second verse) has them as verse 1, whatever row they stood
    in: words printed once are sung by every verse, and the app sings verse 1's words in a measure
    no other verse has words in. Changes the notes."""
    by_measure: dict[int, list[dict]] = {}
    for note in melody:
        by_measure.setdefault(note["measure"], []).append(note)
    for notes in by_measure.values():
        verses = {verse for note in notes for verse, text in note.get("lyrics", {}).items() if text}
        # One line all the same when no note has words of two verses: a line on a curved page read
        # as two rows ("thanks," a little lower than "the courts of the Lord").
        if verses == {"1"} or not verses or any(len(note.get("lyrics", {})) > 1 for note in notes):
            continue
        for note in notes:
            if note.get("lyrics"):
                note["lyrics"] = {"1": next(iter(note["lyrics"].values()))}


def _rows(lines: list[dict], step: float) -> list[list[dict]]:
    """The rows of words under one line of music, top to bottom. `lines` is put in order of
    height (the caller goes on using it so). A piece of text opens a new row when it stands
    more than `step` (somewhat under half a letter's height) below the middle of the row
    being filled. Measured from the middle of the row, not from the piece just before: on a
    page that curves, a word half-way between two verses would otherwise tie them into one row,
    and two verses would land on the same notes."""
    lines.sort(key=lambda line: line["y"])
    rows: list[list[dict]] = [[lines[0]]]
    for line in lines[1:]:
        if line["y"] - median(piece["y"] for piece in rows[-1]) > step:
            rows.append([])
        rows[-1].append(line)
    return rows


def _real_verses(melody: list[dict], verses_used: int) -> int:
    """Take away "verses" that are only a stray mark or two, and say how many verses are left.

    On a page nobody sings from (a piano piece) the reader still finds a letter here and
    there between the staves: a finger number read as verse "6" would make the whole piece
    play six times. A verse is believed when it has at least four syllables, or a syllable
    on a good part of the notes (a last page of two measures: "A-men").
    """
    if not verses_used:
        return 0
    count: dict[str, int] = {}
    for note in melody:
        for verse in note.get("lyrics", {}):
            count[verse] = count.get(verse, 0) + 1
    real = {verse for verse, found in count.items() if found >= 4 or found >= 0.3 * len(melody)}
    # A short line beside a real one is a verse too: the last measure of a song on the next page
    # ("1. save us all." over three notes, four verses of it) has as few syllables in every verse.
    # It is believed when, in the measures it has words in, a real verse has no more than it has.
    # And only a verse next in number to those believed: "7" beside verse 1 is a finger number.
    if real:
        for verse, found in sorted(count.items(), key=lambda item: int(item[0])):
            if verse in real or found < 2 or int(verse) > max(int(other) for other in real) + 1:
                continue
            where = {note.get("measure") for note in melody if verse in note.get("lyrics", {})}
            beside = [sum(1 for note in melody if note.get("measure") in where and other in note.get("lyrics", {})) for other in real]
            if any(2 <= there <= found for there in beside):
                real = real | {verse}
    if len(real) < len(count):
        for note in melody:
            if "lyrics" in note:
                note["lyrics"] = {verse: text for verse, text in note["lyrics"].items() if verse in real}
                if not note["lyrics"]:
                    del note["lyrics"]
    return max((int(verse) for verse in real), default=0)


def _edges(measures: list[dict], text_left: float, text_right: float) -> tuple[bool, list[float]]:
    """Where one measure of a line of music ends and the next begins, from the notes found in
    them, and whether the measures could be told apart that way at all."""
    trusted = all(b["left"] > a["right"] - 20 for a, b in zip(measures, measures[1:]))
    if trusted:
        edges = [min(measures[0]["left"], text_left) - 1]
        edges += [(a["right"] + b["left"]) / 2 for a, b in zip(measures, measures[1:])]
        edges.append(max(measures[-1]["right"], text_right) + 1)
    else:
        edges = _edges_by_middles(measures, text_left, text_right)
        trusted = edges is not None  # (the heads count again, each inside its measure's edges: see the callers)
        if edges is None:
            # The engine put measures on top of each other: share the row of words evenly.
            width = (text_right - text_left) / len(measures)
            edges = [text_left + width * i for i in range(len(measures) + 1)]
    return trusted, edges


def _edges_by_middles(measures: list[dict], text_left: float, text_right: float) -> list[float] | None:
    """The edges of measures that overlap only because a few notes were put in the measure beside
    theirs: each measure still has its middle (the median of its notes) clearly right of the one
    before. An edge then lies between the notes of the two that are on their own side of the other's
    middle. (Sharing the row of words evenly, the other way out, is wrong whenever the words do not
    run the whole line: a line that ends in a long "Glo-" had its few syllables spread over every
    measure.) None when the middles do not follow each other."""
    middles = []
    for measure in measures:
        xs = sorted(float(note["x"]) for note in measure.get("notes", []) if "x" in note)
        if not xs:
            return None
        middles.append(xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2)
    if any(b <= a + 20 for a, b in zip(middles, middles[1:])):
        return None
    edges = [min(measures[0]["left"], text_left) - 1]
    for index in range(len(measures) - 1):
        before = [float(n["x"]) for n in measures[index]["notes"] if "x" in n and n["x"] < middles[index + 1]]
        after = [float(n["x"]) for n in measures[index + 1]["notes"] if "x" in n and n["x"] > middles[index]]
        low, high = max(before), min(after)
        edges.append((low + high) / 2 if low <= high else (middles[index] + middles[index + 1]) / 2)
    edges.append(max(measures[-1]["right"], text_right) + 1)
    if any(b <= a for a, b in zip(edges, edges[1:])):
        return None
    return edges


def _places(notes: list[dict], heads: list[dict], exact: bool, left: float, right: float,
            measure_length: float, columns: dict[float, float] | None = None, held: bool = False) -> list[tuple[float, dict]]:
    """Where the notes of one measure that a syllable can start on stand: (x, note), in the order sung.
    `held`: the notes that only hold on a tie count too (see _hang: a tie some verses do not sing).

    `heads` are the note heads the engine saw in that measure of the staff. A head is one note's
    place only where the page is exact (a choir page, or words that came as text): the same pitch
    sung twice has two heads, and a note that only holds on a tie has a head too, which is not the
    place of the note after it. On a photo the heads are as sure as that too: every note takes a head of
    its own, in order (once the same pitch sung three times in a row stood on one head, and a row short of
    a word slid along a note). A note without a head of its own stands where its beat falls between
    `left` and `right`.

    `columns` is given for a choir page (see _columns): where the notes of this singer stand in
    the measure, by their beats. A note then stands there."""
    targets = notes if held else (_singable(notes) or notes)
    walk = notes
    spots = sorted(heads, key=lambda n: n["x"])
    top_voice = [s for s in spots if s["voice"] == min(v["voice"] for v in spots)]
    if len(top_voice) >= len(walk):
        spots = top_voice  # the melody's own noteheads, not the alto's beside them
    after = float("-inf")
    placed: list[tuple[float, dict]] = []
    used: set[int] = set()
    wanted = {id(note) for note in targets}
    for note in walk:
        x = _column_at(columns, note.get("beat")) if columns else None
        match = None if x is not None else next((s for s in spots if s["x"] >= after - 8 and s.get("midi") == note.get("midi")
                                                 and id(s) not in used), None)
        if match is not None:
            x = float(match["x"])
            after = x
            used.add(id(match))
        if id(note) not in wanted:
            continue  # held over from the note before: its head is taken, no syllable starts here
        if x is None:
            share = min(1.0, max(0.0, (note.get("beat", 1) - 1) / measure_length))
            x = left + (right - left) * (0.1 + 0.8 * share)
        # Notes stay in the order they are sung, whatever the positions claim.
        x = max(x, placed[-1][0]) if placed else x
        placed.append((x, note))
    return placed


def _column_at(columns: dict[float, float], beat: float | None) -> float | None:
    """Where a beat of a measure stands, from the columns of the beats that were seen: its own
    column, or between the columns of the beats before and after it. None when that cannot be said."""
    if beat is None:
        return None
    before = after = None
    for at, x in columns.items():
        if abs(at - beat) < 0.02:
            return x
        if at < beat and (before is None or at > before[0]):
            before = (at, x)
        if at > beat and (after is None or at < after[0]):
            after = (at, x)
    if before is None or after is None:
        return None
    return before[1] + (after[1] - before[1]) * (beat - before[0]) / (after[0] - before[0])


def _columns(staves: list[tuple[list[dict[int, list[dict]]], dict[int, list[dict]]]],
             near: float) -> list[list[dict[int, dict[float, float]]]]:
    """Where the notes of each singer stand in one line of music of a choir page: for every staff,
    for each of its singers, {measure: {beat: x}}.

    A note stands where the engine saw its head. That place is often a few pixels off and now
    and then far off (the upper note of a chord above all), and notes that start together are
    printed one above the other, in every staff. So a head that stands alone, with no other head
    of its own staff on that beat within `near` of it, is moved when the other heads of the system
    on that beat say so together: two or more of them, within `near` of each other, and this one
    further than that from them. It then stands in their middle. Nothing else is taken from
    another staff: the engine often reads the rhythm of two staves differently (a rest missed
    in one), and the same beat is then not the same place.

    `staves` holds, for every sung staff, the notes of its singers and the heads seen on it,
    all measure by measure. Two singers on the same pitch share one head."""
    heads: list[dict[int, dict[tuple[float, int | None], float]]] = []  # per staff: {measure: {(beat, pitch): x}}
    for singers, heads_by_measure in staves:
        found: dict[int, dict[tuple[float, int | None], float]] = {}
        for number in {number for notes in singers for number in notes}:
            wanted = sorted({(round(note["beat"], 2), note.get("midi")) for notes in singers
                             for note in notes.get(number, []) if note.get("beat") is not None},
                            key=lambda pair: pair[0])
            spots = sorted(heads_by_measure.get(number, []), key=lambda n: n["x"])
            used: set[int] = set()
            before = float("-inf")  # where the beat before this one stands (its leftmost head)
            here: list[float] = []
            last = None
            for beat, midi in wanted:
                if beat != last:
                    before, here, last = (min(here) if here else before), [], beat
                match = next((s for s in spots if s["x"] >= before - 8 and s.get("midi") == midi and id(s) not in used), None)
                if match is None:
                    continue
                used.add(id(match))
                here.append(float(match["x"]))
                found.setdefault(number, {})[(beat, midi)] = float(match["x"])
        heads.append(found)
    columns: list[list[dict[int, dict[float, float]]]] = []
    for slot, (singers, _) in enumerate(staves):
        columns.append([])
        for notes_by_measure in singers:
            mine: dict[int, dict[float, float]] = {}
            for number, notes in notes_by_measure.items():
                places: dict[float, float] = {}
                for note in notes:
                    if note.get("beat") is None:
                        continue
                    key = (round(note["beat"], 2), note.get("midi"))
                    x = heads[slot].get(number, {}).get(key)
                    if x is None:
                        continue
                    own = [at for (beat, midi), at in heads[slot].get(number, {}).items() if beat == key[0] and midi != key[1]]
                    if not any(abs(at - x) <= near for at in own):
                        others = own + [at for other, found in enumerate(heads) if other != slot
                                        for (beat, _), at in found.get(number, {}).items() if beat == key[0]]
                        if len(others) >= 2 and max(others) - min(others) <= near and abs(median(others) - x) > near:
                            x = median(others)
                    places.setdefault(key[0], x)
                ordered = [x for _, x in sorted(places.items())]
                if places and all(b > a for a, b in zip(ordered, ordered[1:])):  # else the heads are not to be believed here
                    mine[number] = places
            columns[-1].append(mine)
    return columns


def _hang(rows: list[list[dict]], lines: list[dict], measures: list[dict], melody_by_measure: dict[int, list[dict]],
          reach_left: float, reach_right: float, measure_length: float, sure_words: set[str],
          lower_by_measure: dict[int, list[dict]] | None = None, beside: dict | None = None) -> int:
    """Hang the rows of words found under one line of music on its notes, a verse for each row.
    Returns the highest verse number used (0 when nothing was sung here).

    `lower_by_measure` is given for a staff of a choir piece (the notes of its lower singer).
    There the first row is the words, always verse 1 whatever figure it starts with, and a
    second row is what the lower singer sings where the two differ: see _hang_lower.
    `beside` is given with it: who else may sing a syllable of the first row (see _not_mine)."""
    choir = lower_by_measure is not None
    # Words that came with the page as text stand exactly under their notes; so do the heads on a choir page.
    exact = choir or all(line.get("given") for line in lines)
    verses_used = 0
    text_left = max(reach_left, min(line["left"] for line in lines))
    text_right = min(reach_right, max(line["right"] for line in lines))
    trusted, edges = _edges(measures, text_left, text_right)

    places: dict[int, list[tuple[float, dict]]] = {}
    with_held: dict[int, list[tuple[float, dict]]] = {}
    for position, measure in enumerate(measures):
        heads = [n for n in measure["notes"] if n["staff"] == 1 and edges[position] <= n["x"] <= edges[position + 1]] if trusted else []
        notes_here = melody_by_measure.get(measure["number"], [])
        places[measure["number"]] = _places(notes_here, heads, exact,
                                            edges[position], edges[position + 1], measure_length,
                                            (beside or {}).get("columns", {}).get(measure["number"]))
        if not choir and len(_singable(notes_here)) < len(notes_here):
            # A tie drawn with dashes is sung by some verses and not by others ("Sound__ the" over
            # two tied notes, "Go out to" in another verse): a verse with a syllable too many for
            # the notes that begin a sound has it on the note the tie holds.
            with_held[measure["number"]] = _places(notes_here, heads, exact, edges[position], edges[position + 1],
                                                   measure_length, held=True)

    taken: set[int] = set()
    order = 0
    for row in rows:
        tokens = []
        counted = True
        in_order_of_place = sorted(row, key=lambda line: line["left"])
        for line, following in zip(in_order_of_place, in_order_of_place[1:] + [None]):
            line = _without_borrowed_mark(line, following)
            found = _tokens(line["text"], line["left"], line["right"], line.get("places"), line.get("height"))
            if line.get("given"):
                found = [{**token, "seen": True} for token in found]  # text of the page itself stands where it says
            found = [{**token, "size": line.get("height", line["bottom"] - line["top"])} for token in found]
            if len(found) == 1 and line["score"] < 0.85:
                found[0]["text"] = _known_word(found[0]["text"], sure_words)
            tokens += found
        if not tokens or sum(bool(_BARE_CHORD.match(t["text"])) for t in tokens) >= 0.7 * len(tokens):
            continue  # a row of chord names, or nothing to sing
        numbered = None
        if tokens and tokens[0]["text"] == "0":
            tokens[0]["text"] = "O"  # "O tidings": the reader takes the letter for a zero
        elif tokens and (numbered := _VERSE_NUMBER.match(tokens[0]["text"])):
            # A figure with next to nothing after it is a finger number or a stray mark, not "verse 6".
            numbered = numbered if len(tokens) >= 3 else None
            tokens = tokens[1:]
        tokens = [t for t in tokens if not _VERSE_NUMBER.match(t["text"])]
        tokens = [t for t in tokens if reach_left <= t["x"] <= reach_right]
        if sum(_hangul(t["text"][0]) for t in tokens) >= 0.7 * max(1, len(tokens)):
            tokens = [t for t in tokens if _hangul(t["text"][0])]  # stray marks in a Korean row
        if choir:
            if not tokens:
                continue
            order += 1
            if order == 2 and _hang_lower(tokens, measures, edges, lower_by_measure):
                verses_used = 1
            if order > 1:
                continue
            verse = 1
            if beside is not None:
                whole = len(tokens)
                tokens = _not_mine(tokens, measures, edges, places, lower_by_measure, beside, measure_length)
                # A row some of whose syllables are someone else's is hung by where it stands: that the
                # rest is as many as the notes is then chance, and counting would shift the whole line.
                counted = len(tokens) == whole
        else:
            order += 1
            verse = int(numbered.group(1)) if numbered else order
            while verse in taken:
                verse += 1
            taken.add(verse)
        in_order = [pair for measure in measures for pair in places.get(measure["number"], [])]
        if counted and tokens and len(tokens) == len(in_order) and all(_hangul(t["text"][0]) for t in tokens):
            # Korean, and exactly one syllable for every note of the line: simply in
            # order. (The positions within a run-together line are only a guess.)
            for token, (_, note) in zip(tokens, in_order):
                note.setdefault("lyrics", {})[str(verse)] = token["text"]
            verses_used = max(verses_used, verse)
            continue
        per_measure: dict[int, list[dict]] = {}
        for token in tokens:
            position = sum(1 for edge in edges[1:-1] if token["x"] >= edge)
            per_measure.setdefault(measures[position]["number"], []).append(token)
        spacing = (edges[-1] - edges[0]) / max(1, sum(len(v) for v in places.values()))
        for words in per_measure.values():
            words.sort(key=lambda w: w["x"])
        # Words are often printed a little left of their notes, and the last syllable before
        # a barline is then the first of the next measure ("자비를 다 | 알아"). It shows in the
        # count: one measure has a syllable too many, right at the barline, and its neighbour
        # has a note to spare. Such a syllable goes over to the neighbour.
        for position in range(len(measures) - 1):
            here, there = measures[position]["number"], measures[position + 1]["number"]
            left, right = per_measure.get(here, []), per_measure.get(there, [])
            room_left, room_right = len(places.get(here) or []), len(places.get(there) or [])
            if not room_left or not room_right:
                continue
            # A measure that only holds on what was begun before (the long note a line ends on, tied over
            # the barline) starts no syllable: the word printed at that barline stays with the note it is
            # sung on ("and grace!___": "grace" on the note before the barline, held on after it).
            if not all(any(note.get("tie") not in ("stop", "continue") for _, note in places[number]) for number in (here, there)):
                continue
            # Notes that have this verse's words already (words printed once for every verse, hung
            # before the verses: "near;" and then "see," at the barline) are no room for more.
            room_left -= sum(1 for _, note in places[here] if str(verse) in note.get("lyrics", {}))
            room_right -= sum(1 for _, note in places[there] if str(verse) in note.get("lyrics", {}))
            edge = edges[position + 1]
            if len(left) > room_left and len(right) < room_right and edge - left[-1]["x"] < spacing:
                per_measure.setdefault(there, []).insert(0, left.pop())
            elif len(right) > room_right and len(left) < room_left and right[0]["x"] - edge < spacing:
                per_measure.setdefault(here, []).append(right.pop(0))
        for number, words in per_measure.items():
            targets = places.get(number)
            if not targets or not words:
                continue
            if len(words) > len(targets) and len(with_held.get(number, [])) > len(targets):
                targets = with_held[number]
            # A quick note right after a longer one is the likeliest to be sung on the
            # syllable before it, so it is the first to go without a word.
            # (On a choir page the heads are exact, but a word is only where it was seen: a piece
            # of a read line without letter places, or several syllables read as one word, is not.)
            extra = _quick_notes(targets, spacing, exact and (not choir or all(w.get("seen") for w in words)))
            share = _sharing(words, beside["height"]) if beside else None
            for place, word in zip(_match([w["x"] for w in words], [x for x, _ in targets], extra, share), words):
                lyrics = targets[place][1].setdefault("lyrics", {})
                key = str(verse)
                lyrics[key] = f"{lyrics[key]} {word['text']}" if key in lyrics else word["text"]
        verses_used = max(verses_used, verse)
    for number in (beside or {}).get("split", ()):
        # The lower singer has words of their own in this measure (see _not_mine). A note there
        # that starts together with a note of the upper singer starts on the same syllable:
        # one row of words is printed for both, and it stands under that beat once.
        # And the other way round: a note the upper singer is holding, without a word, when the
        # lower one comes in with a syllable of their own is the same word begun earlier ("산" under
        # the bass's entry, the tenor on the first beat already). Only where the upper singer goes
        # on with this row later in the measure: a held note alone belongs to the words before it
        # or to the row of the staff above, and the lower singer's words are an echo.
        for note in _singable(lower_by_measure.get(number, [])):
            held = next((other for _, other in places.get(number, [])
                         if other["beat"] + 0.02 < note["beat"] < other["beat"] + other["duration"] - 0.02), None)
            if ("1" in note.get("lyrics", {}) and held is not None and "lyrics" not in held
                    and any("1" in other.get("lyrics", {}) and other["beat"] > held["beat"] for _, other in places[number])):
                held["lyrics"] = {"1": note["lyrics"]["1"].split()[0]}
        for note in _singable(lower_by_measure.get(number, [])):
            same = next((other for _, other in places.get(number, []) if abs(other["beat"] - note["beat"]) < 0.02), None)
            if "lyrics" not in note and same is not None and "1" in same.get("lyrics", {}):
                note["lyrics"] = {"1": same["lyrics"]["1"]}
    return verses_used


def _not_mine(tokens: list[dict], measures: list[dict], edges: list[float], places: dict[int, list[tuple[float, dict]]],
              lower_by_measure: dict[int, list[dict]], beside: dict, measure_length: float) -> list[dict]:
    """Take out of the first row of words under a staff of a choir piece the syllables its upper
    singer cannot be singing, and return the rest.

    A syllable is printed under the note it is sung on. Where the upper singer starts no note
    at that place and someone else does, the syllable is theirs: the lower singer of the same
    staff (who comes in with words of their own while the upper one holds a long note), or the
    staff below, which reads the same row from underneath (the men sing on while the women
    rest). The lower singer's are hung here; those of the staff below are left in
    `beside["left"]`, measure by measure, for _serve_below.

    Places are those of _columns. A syllable leaves the upper singer only
    when all of this holds: it was seen where it stands (letter by letter, or as text of the
    page; a place shared out of a read line's width is too rough); it stands within half a staff's height of a beat on which another
    singer starts a note and the upper one does not; the nearest note of the upper singer is
    further off by a quarter of that height or more (words are not printed to the pixel); and
    either the measure has more syllables than the upper singer has notes, or that nearest
    note is more than half a staff's height away. A syllable that could be the upper singer's
    stays the upper singer's. The measures in which the lower singer got words are noted in
    `beside["split"]`.
    """
    near, clear = 0.5 * beside["height"], 0.25 * beside["height"]
    below_upper, below_lower = beside["below"]
    mine: list[dict] = []
    lower: dict[int, list[dict]] = {}
    per_measure: dict[int, list[dict]] = {}
    for token in tokens:
        position = sum(1 for edge in edges[1:-1] if token["x"] >= edge)
        per_measure.setdefault(position, []).append(token)
    lower_places: dict[int, list[tuple[float, dict]]] = {}
    for position, words in per_measure.items():
        number = measures[position]["number"]
        below = _singable(below_upper.get(number, [])) + _singable(below_lower.get(number, []))
        if not places.get(number):
            # Nobody sings on this staff in this measure: the row is read from the staff below.
            if below:
                beside["left"].setdefault(number, []).extend(words)
            continue
        if not beside["columns"].get(number):
            mine += words
            continue
        heads = [n for n in measures[position]["notes"] if n["staff"] == 1]
        lower_places[number] = _places(lower_by_measure.get(number, []), heads, True, edges[position],
                                       edges[position + 1], measure_length, beside["lower_columns"].get(number))
        own_beats = [note["beat"] for _, note in places[number]]
        low_beats = [note["beat"] for _, note in lower_places[number]]
        below_beats = [note["beat"] for note in below]

        def starts(beats: list[float], beat: float) -> bool:
            return any(abs(beat - other) < 0.02 for other in beats)

        elsewhere = [(note["beat"], x) for x, note in lower_places[number]]
        elsewhere += [(beat, x) for seen in beside["below_columns"] for beat, x in seen.get(number, {}).items()
                      if starts(below_beats, beat)]
        for token in words:
            # The upper singer's note may stand over any letter of a long syllable (see _tokens).
            own = min(max(token.get("from", token["x"]) - x, x - token.get("to", token["x"]), 0.0) for x, _ in places[number])
            others = [(abs(x - token["x"]), beat) for beat, x in elsewhere if not starts(own_beats, beat)]
            other, beat = min(others, default=(float("inf"), None))
            if not token.get("seen") or other > near or own < other + clear or (len(words) <= len(places[number]) and own <= near):
                mine.append(token)
                continue
            if starts(low_beats, beat):
                lower.setdefault(number, []).append(token)
            if starts(below_beats, beat):
                beside["left"].setdefault(number, []).append(token)
    for number, words in lower.items():
        spots = lower_places[number]
        for place, word in zip(_match([w["x"] for w in words], [x for x, _ in spots]), words):
            _add_word(spots[place][1], word["text"])
        beside.setdefault("split", set()).add(number)
    return mine


def _without_borrowed_mark(line: dict, following: dict | None) -> dict:
    """A read piece of words without the mark at its end, when that mark stands where the next
    piece of the same row has already begun: the reader made it out of the first strokes of
    the next letter ("있!" right before "도다", where "있도다" is printed)."""
    text = line["text"].rstrip()
    if following is None or not text or text[-1] not in ",.!?" or line.get("given"):
        return line
    places = line.get("places")
    at = places[len(text) - 1] if places and len(places) == len(line["text"]) else None
    height = line.get("height", line["bottom"] - line["top"])
    if (at is not None and at >= following["left"]) or (at is None and line["right"] - following["left"] > 0.25 * height):
        return {**line, "text": text[:-1], **({"places": places[:len(text) - 1]} if at is not None else {})}
    return line


def _quick_notes(targets: list[tuple[float, dict]], spacing: float, exact: bool) -> list[float]:
    """What it costs to put a syllable on each note of a measure, on top of how far away it is.

    A quick note right after a longer one is the likeliest to be sung on the syllable before
    it, so it is the first to go without a word. On a photo of a hymn, where the places of
    words and notes are rough, that weighs as much as three quarters of the room a note has.
    Where the places are exact (words that came as text, or seen letter by letter on a choir page) the place decides, and
    this only settles a syllable that stands about half-way between such a note and the next:
    a quarter of the way to its neighbour. ("주 의 이 - 름": an eighth and two sixteenths, the
    syllable printed under the first sixteenth is sung there.)"""
    costs = []
    for i, (x, note) in enumerate(targets):
        if not (i and note["duration"] <= 0.25 and targets[i - 1][1]["duration"] > note["duration"]):
            costs.append(0.0)
        elif not exact:
            costs.append(0.75 * spacing)
        else:
            costs.append(0.25 * (targets[i + 1][0] - x if i + 1 < len(targets) else x - targets[i - 1][0]))
    return costs


def _add_word(note: dict, text: str) -> None:
    """One more syllable of the first verse on this note (after what it already has)."""
    lyrics = note.setdefault("lyrics", {})
    lyrics["1"] = f"{lyrics['1']} {text}" if "1" in lyrics else text


def _singable(notes: list[dict]) -> list[dict]:
    """The notes a syllable can start on: not the ones that only hold on a note begun before."""
    return [note for note in notes if note.get("tie") not in ("stop", "continue")]


def _hang_lower(tokens: list[dict], measures: list[dict], edges: list[float], lower_by_measure: dict[int, list[dict]]) -> bool:
    """A second row of words under a staff of a choir piece: what its lower singer sings where the
    two singers differ (an echo, a word sung later). It is hung on the lower singer's notes,
    measure by measure, and only where there is exactly one syllable for every note: the row
    shows no more than its words, so anything else would be a guess. True when something was hung."""
    per_measure: dict[int, list[dict]] = {}
    for token in tokens:
        position = sum(1 for edge in edges[1:-1] if token["x"] >= edge)
        per_measure.setdefault(measures[position]["number"], []).append(token)
    hung = False
    for number, words in per_measure.items():
        notes = _singable(lower_by_measure.get(number, []))
        if len(notes) != len(words) or any("lyrics" in note for note in notes):
            continue
        for note, word in zip(notes, sorted(words, key=lambda w: w["x"])):
            note["lyrics"] = {"1": word["text"]}
        hung = True
    return hung


# Words printed between the staves that tell how to sing or play, not what to sing.
_MARKS = {"p", "pp", "ppp", "mp", "mf", "f", "ff", "fff", "sf", "sfz", "fp", "rit", "ritard", "rall", "accel", "cresc",
          "decresc", "dim", "div", "unis", "unison", "solo", "soli", "tutti", "mel", "melody", "descant", "legato",
          "marcato", "molto", "poco", "piu", "meno", "mosso", "ten", "tempo", "opt", "lib", "ad", "freely", "slower",
          "faster", "broadly", "sub", "subito", "sempre", "simile", "ped", "gliss", "fine", "coda", "segno",
          # who sings: "Soprano & Alto", "Tenor & Bass" printed at the staff
          "soprano", "sopranos", "alto", "altos", "tenor", "tenors", "bass", "basses", "baritone", "sop", "piano"}


def _marking(text: str) -> bool:
    """Is this read line an instruction ("mp", "rit.", "a tempo", "(rejoin section)") rather than words to sing?"""
    plain = text.strip()
    if any(_hangul(ch) for ch in plain):
        return False
    if re.fullmatch(r"[(（\[].*[)）\]]", plain):
        return True  # a remark in brackets
    if re.search(r"=\s*\d", plain):
        return True  # the speed: a note, "=", and a number
    words = re.findall(r"[^\W\d_]+", plain.lower())
    # "a" on its own could be sung; beside such words ("a tempo", "poco a poco") it is one of them.
    return any(word in _MARKS for word in words) and all(word in _MARKS or word == "a" for word in words)


# Chord names printed for whoever accompanies: "FM7", "C7sus4", "/F#", "Em7(b5)", "G/B", "F+",
# "F#m7b5", "Bm7-5", "G7(b9,#11)", "A7alt"; the reader often runs several together ("C7sus4C7").
# A name is a letter A to G (or "/" and such a letter) and then only chord signs. Every repeated
# piece begins with a sign that must be there and can be taken one way only, so a long wrong
# word is turned down at once (an earlier pattern took minutes over "C/G/G/G...x").
_CHORD_NAMES = re.compile(
    r"^[(（]?(?:/?[A-G](?:maj|min|dim|aug|sus|add|alt|omit|no|m|M|[+°ø#b♭♯,()（）-]|\d)*)+\.?$")
_NO_CHORD = re.compile(r"^[(（]?N\.?C\.?[)）]?$")  # "N.C.": no chord here

# More of what stands between the staves of a piano piece and is played, not sung. These are
# everyday words as well ("time", "only"), so they are kept apart from _MARKS: a line of a hymn
# is still read when it holds nothing else. They only keep a piano page from counting as a hymn.
_PLAYING = {"time", "only", "play", "repeat", "fade", "pedal", "corda", "corde", "una", "tre", "loco", "bassa", "sim",
            "tr", "verse", "chorus", "intro", "interlude", "bridge", "outro", "ending", "al", "and", "to", "the",
            "da", "dal", "capo", "con", "senza", "hand", "left", "right", "both", "hands", "times", "x"}
# "D.S.", "D.C.", "L.H.", "R.H.", "m.d.", "m.s.", "1st", "2nd", "8va"
_PLAYING_SHORT = re.compile(r"^[(（]?(?:[DdLlRrMm]\.?[SsCcHhDdGg]\.?|\d+(?:st|nd|rd|th|va|vb|ma|mb)\.?|\d+[xX]\.?)[)）,:]?$")


def words_between_staves(staves: list[dict], items: list[dict]) -> int:
    """How many words to sing stand between two staves of a page: the most found in one gap.

    staves are the boxes reader.py noted, from the top down; a gap is the room under one staff
    and above the next, within the staves' width. That is where a hymn has its verses, whichever
    way its staves are paired, and a line of verse fills its gap with words. Chord names, playing
    instructions, numbers, single letters and names left of the staff are not words to sing.
    What stands above the first staff (title, speed) or under the last (who wrote it) is not
    looked at. The most in one gap is the answer, not the sum: the text reader takes the odd
    note or sign for a letter, a few on a page, never a row of them.
    """
    found = [0] * max(len(staves) - 1, 0)
    for item in items:
        if item.get("score", 1) < 0.5:
            continue
        text = " ".join(str(item["text"]).split())
        if not text or _marking(text):
            continue
        x = (item["left"] + item["right"]) / 2
        y = item.get("y", (item["top"] + item["bottom"]) / 2)
        for gap, (upper, lower) in enumerate(zip(staves, staves[1:])):
            left, right = min(upper["x0"], lower["x0"]), max(upper["x1"], lower["x1"])
            if left <= x <= right and _line_at(upper, "bottom", x) < y < _line_at(lower, "top", x):
                found[gap] += sum(1 for word in text.split() if _to_sing(word))
                break
    return max(found, default=0)


def _to_sing(word: str) -> bool:
    if any(_hangul(ch) for ch in word):
        return True  # Korean is sung a written syllable at a time, so one sign is a word
    letters = sum(1 for ch in word if ch.isalpha())
    if letters < 2 or _CHORD_NAMES.match(word) or _NO_CHORD.match(word) or _PLAYING_SHORT.match(word):
        return False
    return not _marking(word) and word.strip(".,:;!()（）[]").lower() not in _PLAYING


def _line_at(box: dict, line: str, x: float) -> float:
    """How high a staff's top or bottom line runs at x (a staff on a photo is rarely level)."""
    span = box["x1"] - box["x0"]
    share = (x - box["x0"]) / span if span else 0.0
    return box[line + "0"] + (box[line + "1"] - box[line + "0"]) * share


def _staff_height(box: dict) -> float:
    return max(8.0, ((box["bottom0"] - box["top0"]) + (box["bottom1"] - box["top1"])) / 2)


def staff_labels(layout: dict, items: list[dict]) -> list[str]:
    """What is printed left of each sung staff ("S", "S 2", "B", "Sop."), top to bottom; "" where nothing was read.

    The name stands left of the staff's left end, at the staff's own height. It is printed
    again on every line of music, so the reading seen most often on the page is taken.
    """
    seen: list[dict[str, int]] = [{} for _ in range(layout.get("slots") or 0)]
    for system in layout.get("systems") or []:
        for box in system.get("sung") or []:
            if not 0 <= box["slot"] < len(seen):
                continue
            height = _staff_height(box)
            best = None
            for item in items:
                text = " ".join(item["text"].split())
                if not 0 < len(text) <= 10 or not any(ch.isalpha() for ch in text) or item.get("score", 1) < 0.5:
                    continue
                if _marking(text) or item["right"] > box["x0"] + 0.3 * height:
                    continue
                y = item.get("y", (item["top"] + item["bottom"]) / 2)
                if not box["top0"] - 0.3 * height < y < box["bottom0"] + 0.3 * height:
                    continue
                if best is None or item["right"] > best[0]:
                    best = (item["right"], text)  # the one nearest the staff
            if best:
                # "S2" and "S 2" are the same name: written one way.
                text = re.sub(r"(?<=[^\W\d_])(?=\d)", " ", best[1])
                seen[box["slot"]][text] = seen[box["slot"]].get(text, 0) + 1
    return [max(counts, key=counts.get) if counts else "" for counts in seen]


def _choir_title(items: list[dict], first_staff_y: float, music: tuple[float, float] | None = None) -> str:
    """The title of a choir piece (see _title)."""
    return _title(items, first_staff_y, music)


def _add_choir_lyrics(song: dict, musicxml: str, items: list[dict], layout: dict, every: list[dict] | None = None) -> dict:
    """Words on a choir page with piano: each row of words goes to the sung staff it is printed under.

    Where a staff's words are looked for is known exactly here, from the staves themselves:
    below its bottom line and above the top line of the next staff of the same system
    (another sung staff, or the piano), and below the last staff of a system only as far
    as the next system. Nothing is ever looked for in a system the piano plays alone, nor
    between the piano's staves. The words go to the upper singer of the staff (line 0).

    The first row under a staff is its words, verse 1. A second row is hardly ever a second
    verse in a choir piece: it is what the other singer of that staff sings where the two
    differ, and goes to the lower singer (line 1) where it fits; taken as a verse it would
    make the whole piece play twice. Where a staff has no words of its own in a measure (the
    men read the row printed under the women's staff) it gets a copy of the words of the
    staff above, if there are as many syllables as it has notes there.
    """
    from .convert import shared_numbers, staff_measures

    systems = layout.get("systems") or []
    tops = [min(box["top0"], box["top1"]) for system in systems for box in (system.get("sung") or []) + (system.get("piano") or [])]
    if items and tops:
        boxes = [box for system in systems for box in (system.get("sung") or []) + (system.get("piano") or [])]
        first = min(boxes, key=lambda box: min(box["top0"], box["top1"]))
        _set_tempo(song, items, min(tops), space=(first["bottom0"] - first["top0"]) / 4,
                   middle=(min(box["x0"] for box in boxes) + max(box["x1"] for box in boxes)) / 2)
    numbering = shared_numbers(staff_measures(musicxml))
    if not items or numbering is None:
        return song
    maps, starts, _ = numbering
    if len(maps) != layout.get("slots") or len(starts) != len(systems):
        return song  # the file and the layout do not tell the same story
    bodies = re.findall(r"<part\s[^>]*>.*?</part>", musicxml, re.S)
    targets: dict[int, dict[int, list[dict]]] = {}
    lower: dict[int, dict[int, list[dict]]] = {}
    for part in song.get("parts") or []:
        if part.get("line") in (0, 1):
            by_measure = (lower if part["line"] else targets).setdefault(part.get("staff"), {})
            for note in part["notes"]:
                by_measure.setdefault(note["measure"], []).append(note)
    divided = [bool(staff.get("divided")) for staff in song.get("staves") or []]

    boxes = [box for system in systems for box in (system.get("sung") or []) + (system.get("piano") or [])]
    if not boxes:
        return song
    title = _choir_title(every if every is not None else items, min(min(box["top0"], box["top1"]) for box in boxes) - 20,
                         (min(box["x0"] for box in boxes), max(box["x1"] for box in boxes)))
    if title and not song.get("title"):
        song["title"] = title

    time = song.get("time") or {}
    measure_length = (time.get("beats") or 4) * 4 / (time.get("beatType") or 4)
    sure_words = {t["text"] for item in items if item["score"] >= 0.95
                  for t in _tokens(item["text"], item["left"], item["right"]) if len(t["text"]) >= 4}
    candidates = [item for item in items if item["score"] >= MIN_SCORE and not _marking(item["text"])]
    # On a page sung in Korean only Korean is words: beams, note heads and flats between the
    # staves are read as stray letters and digits ("1Q", "b") and would be hung on notes.
    # They are blanked out rather than cut out, so every syllable keeps its place in its line.
    if sum(_hangul(ch) for item in candidates for ch in item["text"]) >= 6:
        candidates = [{**item, "text": "".join(ch if _hangul(ch) or ch in " ,.!?" else " " for ch in item["text"])}
                      for item in candidates if any(_hangul(ch) for ch in item["text"])]

    verses_used = 0
    for index, system in enumerate(systems):
        staves = sorted((system.get("sung") or []) + (system.get("piano") or []), key=lambda box: box["top0"])
        first = starts[index]
        last = starts[index + 1] if index + 1 < len(starts) else float("inf")
        sung = [box for box in sorted(system.get("sung") or [], key=lambda box: box["top0"]) if 0 <= box["slot"] < len(maps)]
        # The note heads of every sung staff in this line of music, measure by measure. A measure
        # is as wide as the notes of all of them together: a staff that rests in it still has
        # the measure, and words printed there are not pushed on to its nearest notes.
        heads: dict[int, dict[int, list[dict]]] = {}
        for box in sung:
            for note in note_positions(bodies[box["slot"]]):
                number = maps[box["slot"]].get(note["measure"])
                if number is not None and first <= number < last:
                    heads.setdefault(box["slot"], {}).setdefault(number, []).append({**note, "staff": 1})
        wide: dict[int, list[float]] = {}
        for by_measure in heads.values():
            for number, group in by_measure.items():
                wide.setdefault(number, []).extend(n["x"] for n in group)
        columns = dict(zip((box["slot"] for box in sung), _columns(
            [([targets.get(box["slot"], {}), lower.get(box["slot"], {})], heads.get(box["slot"], {})) for box in sung],
            0.4 * median(_staff_height(box) for box in sung)))) if sung else {}
        left_over: dict[int, dict[int, list[dict]]] = {}
        lined: dict[int, tuple] = {}
        for box in sung:
            slot = box["slot"]
            if not wide:
                continue  # nobody sings in this system
            measures = [{"number": number, "left": min(xs), "right": max(xs), "notes": heads.get(slot, {}).get(number, [])}
                        for number, xs in sorted(wide.items())]

            height = _staff_height(box)
            under = next((other for other in staves if other["top0"] > box["top0"]), None)
            room = 0.35 * height
            below = under if any(under is other for other in sung) else None
            if under is None:
                # The lowest staff of the system: its words end where the next system begins.
                later = [other for following in systems[index + 1:index + 2]
                         for other in (following.get("sung") or []) + (following.get("piano") or [])]
                under = min(later, key=lambda other: other["top0"]) if later else None
                room = height  # tempo words and the like stand above a system
            reach_left, reach_right = box["x0"], box["x1"] + height
            lined[slot] = (measures, reach_left, reach_right, columns[slot][0], height)
            if slot not in heads and below is None:
                continue  # the staff only rests in this system, and nobody reads its words from below
            middle = (box["x0"] + box["x1"]) / 2
            lines = []
            for item in candidates:
                if item["right"] < reach_left or item["left"] > reach_right:
                    continue
                cx = (item["left"] + item["right"]) / 2
                y = item.get("y", (item["top"] + item["bottom"]) / 2)
                bottom = _line_at(box, "bottom", cx)
                floor = _line_at(under, "top", cx) - room if under else bottom + 4 * height
                if bottom + 0.3 * height < y < floor:
                    # Measured from the staff, then put where the staff is at its middle:
                    # the pieces of one row get the same height however the photo leans.
                    lines.append({**item, "y": y - bottom + _line_at(box, "bottom", middle)})
            if not lines:
                continue
            step = 0.45 * median(line.get("height", line["bottom"] - line["top"]) for line in lines)
            rows = _rows(lines, step)
            own_lower = lower.get(slot, {}) if slot < len(divided) and divided[slot] else {}
            beside = {"height": height, "columns": columns[slot][0], "lower_columns": columns[slot][1],
                      "below_columns": columns.get(below["slot"], []) if below else [],
                      "left": left_over.setdefault(slot, {}),
                      "below": (targets.get(below["slot"], {}), lower.get(below["slot"], {})) if below else ({}, {})}
            verses_used = max(verses_used, _hang(rows, lines, measures, targets.get(slot, {}), reach_left, reach_right,
                                                 measure_length, sure_words, lower_by_measure=own_lower, beside=beside))
        # Top down, so that a third staff can take the words the second one was just given.
        for upper, own in zip(sung, sung[1:]):
            if own["slot"] in lined and _serve_below(
                    targets.get(upper["slot"], {}), lower.get(upper["slot"], {}), targets.get(own["slot"], {}),
                    left_over.get(upper["slot"], {}), *lined[own["slot"]], measure_length):
                verses_used = max(verses_used, 1)
    if verses_used:
        song["verses"] = verses_used
    return song


def _serve_below(upper: dict[int, list[dict]], upper_lower: dict[int, list[dict]], own: dict[int, list[dict]],
                 left_over: dict[int, list[dict]], measures: list[dict], reach_left: float, reach_right: float,
                 columns: dict[int, dict[float, float]], height: float, measure_length: float) -> bool:
    """Words printed between two staves are read by both. Give a staff (`own`: its upper singer's
    notes) the words of the row above it, in the measures of one line of music where it has
    none of its own. True when anything was given.

    Two kinds of words come down. Syllables under which the staff above has no note at all
    (`left_over`, see _not_mine) can only be sung here: they are hung on the notes of this staff
    by where they stand. The syllables the staff above does sing are shared, in this order:
    with exactly as many notes here as there are syllables above, note by note in order (the
    same words, whatever the rhythm of each: a dotted figure above, even notes here); else by
    the beat, a note here that starts with a worded note above singing the same syllable. By
    the beat only where every note here starts together with one above (so a syllable held
    over several notes above is held here too), but for a quick note right after a longer one
    while the staff above holds its note: that one is sung on the syllable before it (see
    _quick_notes). Where this staff moves on its own in any other way and the count does not
    fit, it may sing something of its own (an echo, an entry before the others): it gets nothing.

    The staff above has two singers. Where the lower one has words of their own (a second row,
    or syllables under their own notes) and more notes here start with theirs than with the
    upper singer's, this staff moves with them and takes their words.
    """
    given = False
    trusted, edges = _edges(measures, reach_left, reach_right)
    for position, measure in enumerate(measures):
        number = measure["number"]
        every = own.get(number, [])
        notes = _singable(every)
        if not notes or any("lyrics" in note for note in every):
            continue
        words = sorted(left_over.get(number, []), key=lambda w: w["x"])
        if words:
            heads = [n for n in measure["notes"] if n["staff"] == 1 and edges[position] <= n["x"] <= edges[position + 1]] if trusted else []
            spots = _places(every, heads, True, edges[position], edges[position + 1], measure_length, columns.get(number))
            extra = _quick_notes(spots, 0.0, True)
            for place, word in zip(_match([w["x"] for w in words], [x for x, _ in spots], extra, _sharing(words, height)), words):
                _add_word(spots[place][1], word["text"])
            given = True
        free = [note for note in notes if "lyrics" not in note]
        started = [note["beat"] for note in _singable(upper.get(number, [])) + _singable(upper_lower.get(number, []))]
        sounding = [(note["beat"], note["beat"] + note["duration"]) for note in upper.get(number, []) + upper_lower.get(number, [])]

        def together(at: int) -> bool:
            note = notes[at]
            if any(abs(note["beat"] - beat) < 0.02 for beat in started):
                return True
            quick = at > 0 and note["duration"] <= 0.25 and notes[at - 1]["duration"] > note["duration"]
            return quick and any(start - 0.02 <= note["beat"] < end - 0.02 for start, end in sounding)

        def shared(above: list[dict]) -> int:
            return sum(any(abs(a["beat"] - note["beat"]) < 0.02 for a in above) for note in notes)

        # Whose words: those of the singer above this staff moves with. The lower one counts only
        # with words of their own, and only when more notes here start with theirs.
        singers = [[note for note in line.get(number, []) if "1" in note.get("lyrics", {})] for line in (upper, upper_lower)]
        singers = sorted((above for above in singers if above), key=shared, reverse=True)
        moving_along = all(together(at) for at, note in enumerate(notes) if "lyrics" not in note)
        for above in singers:
            if len(above) == len(notes) == len(free):
                # As many notes as syllables: the same words, whatever the rhythm of each.
                for note, word in zip(notes, above):
                    note["lyrics"] = {"1": word["lyrics"]["1"]}
                given = True
                break
            if not moving_along:
                continue
            found = [(note, a["lyrics"]["1"]) for note in free for a in above if abs(a["beat"] - note["beat"]) < 0.02]
            for note, word in found:
                note["lyrics"] = {"1": word}
            if found:
                given = True
                break
    return given


def _known_word(word: str, sure: set[str]) -> str:
    if len(word) < 4 or word in sure:
        return word
    best, best_distance = word, 3
    for candidate in sorted(sure):
        if abs(len(candidate) - len(word)) > 1 or candidate[0].lower() != word[0].lower():
            continue
        distance = _distance(word, candidate)
        if distance < best_distance:
            best, best_distance = candidate, distance
    return best


def _distance(a: str, b: str) -> int:
    """How many letters must change to turn one word into the other."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def _text_slope(items: list[dict]) -> float | None:
    """The tilt of the page, from the lines of words long enough to show it."""
    tilts = [item["slope"] for item in items
             if item.get("slope") is not None and abs(item["slope"]) < 0.3 and item.get("score", 1) >= MIN_SCORE
             and item["right"] - item["left"] > 3 * item.get("height", item["bottom"] - item["top"])]
    return median(tilts) if tilts else None


def _match(words: list[float], notes: list[float], extra: list[float] | None = None,
           share: list[float] | None = None) -> list[int]:
    """Which note each syllable goes under: the nearest one, keeping left-to-right order and
    one syllable per note. Notes left over (a syllable sung over several notes) stay empty.
    Only when there are more syllables than notes do the extra ones share a note.

    `share` is given where the places are exact (a choir page): two syllables may then stand
    on one note even when there are notes enough, as "스도" is printed under one note and the
    note after the next is held without a word. It says for every syllable what going on the
    note of the syllable before it costs on top of the distance (see _sharing), so it happens
    only where a syllable is clearly nearer to that note than to any note of its own."""
    if share is not None and words and len(words) <= len(notes) and any(cost < float("inf") for cost in share[1:]):
        return _match_sharing(words, notes, extra or [0.0] * len(notes), share)
    if len(words) > len(notes):
        chosen, least = [], 0
        for x in words:
            place = min(range(least, len(notes)), key=lambda i: abs(notes[i] - x))
            chosen.append(place)
            least = place
        return chosen
    extra = extra or [0.0] * len(notes)
    far = float("inf")
    # cost[i][j]: best total distance with the first i syllables placed among the first j notes
    cost = [[far] * (len(notes) + 1) for _ in range(len(words) + 1)]
    cost[0] = [0.0] * (len(notes) + 1)
    for i in range(1, len(words) + 1):
        for j in range(i, len(notes) + 1):
            cost[i][j] = min(cost[i][j - 1], cost[i - 1][j - 1] + abs(words[i - 1] - notes[j - 1]) + extra[j - 1])
    chosen, j = [], len(notes)
    for i in range(len(words), 0, -1):
        while cost[i][j] == cost[i][j - 1]:
            j -= 1
        chosen.append(j - 1)
        j -= 1
    return chosen[::-1]


def _sharing(words: list[dict], height: float) -> list[float]:
    """For _match: what it costs each syllable of a measure to stand on the note of the syllable
    before it. Half a staff's height where both were seen where they stand (the reader gave the
    place of each letter, or the words came with the page as text) and they stand side by side
    as the letters of one word do: no further apart than 1.3 times the height of their line.
    Otherwise it cannot be: a place worked out from the width of a whole line is too rough to
    say such a thing, and syllables printed with room between them each have a note of their
    own, however far off the engine saw its head ("나 를 사 랑" under four quarter notes)."""
    def beside(word: dict, before: dict) -> bool:
        size = min(word.get("size") or float("inf"), before.get("size") or float("inf"))
        return bool(word.get("seen") and before.get("seen")) and 0 <= word["x"] - before["x"] <= 1.3 * size
    return [0.5 * height if i and beside(word, words[i - 1]) else float("inf") for i, word in enumerate(words)]


def _match_sharing(words: list[float], notes: list[float], extra: list[float], share: list[float]) -> list[int]:
    """_match where a syllable may also go on the note of the syllable before it, for `share` more."""
    far = float("inf")
    # cost[i][j]: the best total with syllable i on note j; back[i][j]: where syllable i-1 then is.
    cost = [[abs(words[0] - x) + extra[j] for j, x in enumerate(notes)]]
    back: list[list[int]] = [[-1] * len(notes)]
    for i in range(1, len(words)):
        row, origin = [], []
        best, best_at = far, -1  # the cheapest place of the syllable before, left of note j
        for j, x in enumerate(notes):
            here, source = best, best_at
            if cost[i - 1][j] + share[i] < here:
                here, source = cost[i - 1][j] + share[i], j
            row.append(here + abs(words[i] - x) + (extra[j] if source != j else 0.0))
            origin.append(source)
            if cost[i - 1][j] < best:
                best, best_at = cost[i - 1][j], j
        cost.append(row)
        back.append(origin)
    j = min(range(len(notes)), key=lambda at: cost[-1][at])
    chosen = [j]
    for i in range(len(words) - 1, 0, -1):
        j = back[i][j]
        chosen.append(j)
    return chosen[::-1]


def straighten(image_path: str, items: list[dict]) -> str | None:
    """Turn a tilted photo upright, judged by its lines of words. Both readers do far
    better on an upright page. Returns the new file, or None when nothing needs doing."""
    try:
        import math
        from pathlib import Path
        from PIL import Image, ImageOps

        slope = _text_slope(items)
        if slope is None:
            return None
        angle = math.degrees(math.atan(slope))
        if abs(angle) < 2:
            return None
        with Image.open(image_path) as opened:
            picture = ImageOps.exif_transpose(opened).convert("RGB")
        paper = picture.resize((1, 1), Image.BILINEAR).getpixel((0, 0))
        turned = picture.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=paper)
        target = Path(image_path).with_name("straight.jpg")
        turned.save(target, quality=92)
        return str(target)
    except Exception:
        return None


_reader = None
_korean_reader = None
# Both readers are told not to judge which way up each line is. That judge turns a short line
# of big letters upside down now and then ("광 야" was read as "10운", "광야에 서있 네" as
# nonsense that was then thrown away), and a page is upright when it gets here: a tilted
# photo was turned first (straighten), and a page held upside down gives no notes anyway.
_UPRIGHT = {"Global.use_cls": False}
# They are also asked where every single letter of a line stands (see _letter_places).
_SETTINGS = {**_UPRIGHT, "Global.return_word_box": True, "Global.return_single_char_box": True}


def _letter_places(text: str, letters, scale: float, left: float, right: float) -> list | None:
    """Where each character of a read line stands, left to right: one x (its middle) for every
    character of `text`, None for a space. `letters` is what the reader gives for the line when
    asked for single letters: (letter, how sure, four corners) each. None when that does not fit
    the line letter for letter, or runs backwards or outside the line: then nobody knows, and
    the line's width is shared out evenly as before (see _tokens)."""
    try:
        bare = [ch for ch in text if not ch.isspace()]
        if not bare or len(letters) != len(bare):
            return None
        middles = []
        for ch, letter in zip(bare, letters):
            if str(letter[0]) != ch or letter[2] is None:
                return None
            xs = [float(point[0]) / scale for point in letter[2]]
            middles.append((min(xs) + max(xs)) / 2)
        room = 0.05 * (right - left) + 5
        if min(middles) < left - room or max(middles) > right + room or any(b < a for a, b in zip(middles, middles[1:])):
            return None
        rest = iter(middles)
        return [None if ch.isspace() else round(next(rest), 1) for ch in text]
    except Exception:
        return None


def _boxes(result, scale: float) -> list[dict]:
    if result is None or result.txts is None:
        return []
    items = []
    letters = getattr(result, "word_results", None) or ()
    letters = letters if len(letters) == len(result.txts) else [None] * len(result.txts)
    for box, text, score, single in zip(result.boxes, result.txts, result.scores, letters):
        # The four corners run clockwise from the top left of the words, so a tilted
        # line keeps its true height and direction.
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = [(float(p[0]) / scale, float(p[1]) / scale) for p in box]
        items.append({
            "text": str(text), "score": round(float(score), 3),
            "left": round((x0 + x3) / 2, 1), "right": round((x1 + x2) / 2, 1),
            "top": round(min(y0, y1), 1), "bottom": round(max(y2, y3), 1),
            "y": round((y0 + y1 + y2 + y3) / 4, 1),
            "height": round(((x3 - x0) ** 2 + (y3 - y0) ** 2) ** 0.5, 1),
            "slope": round((y1 - y0) / (x1 - x0), 4) if abs(x1 - x0) > 40 else None,
        })
        places = _letter_places(str(text), single, scale, items[-1]["left"], items[-1]["right"]) if single else None
        if places:
            items[-1]["places"] = places
    return items


def _same_words(a: dict, b: dict) -> bool:
    """Do two read lines cover the same spot on the page?"""
    shared = min(a["right"], b["right"]) - max(a["left"], b["left"])
    if shared <= 0.5 * min(a["right"] - a["left"], b["right"] - b["left"]):
        return False
    middle = (max(a["left"], b["left"]) + min(a["right"], b["right"])) / 2

    def height_at(item: dict) -> float:
        return item["y"] + (item.get("slope") or 0.0) * (middle - (item["left"] + item["right"]) / 2)

    return abs(height_at(a) - height_at(b)) < 0.5 * min(a["height"], b["height"])


def _merge(readings: list[list[dict]]) -> list[dict]:
    """Put several readings of one photo together: where they overlap, the fuller one wins."""
    def worth(item: dict) -> tuple:
        return (item["score"] >= MIN_SCORE, sum(ch.isalnum() for ch in item["text"]), item["score"])

    kept: list[dict] = []
    for item in sorted((i for reading in readings for i in reading), key=worth, reverse=True):
        if not any(_same_words(item, other) for other in kept):
            kept.append(item)
    return kept


def _mostly_korean(items: list[dict], crowded: bool = False) -> bool:
    """Is what the Korean reader gave really Korean? `crowded` is for a choir page with piano only."""
    letters = [ch for item in items if item["score"] >= MIN_SCORE for ch in item["text"] if ch.isalpha()]
    if len(letters) >= 8 and sum(_hangul(ch) for ch in letters) >= 0.4 * len(letters):
        return True
    if not crowded:
        return False
    # A page full of notes gives many stray letters (note heads read as "o", flats as "b"),
    # which can outnumber a few lines of words. Clearly read Korean still decides then.
    clear = sum(_hangul(ch) for item in items if item["score"] >= 0.9 for ch in item["text"])
    return clear >= 6 and clear >= 0.2 * len(letters)


def _noted_layout(image_path: str) -> dict | None:
    """What reader.py noted about the staves of a choir page with piano, next to the picture it read."""
    try:
        import json
        from pathlib import Path
        layout = json.loads(Path(image_path).with_suffix(".layout.json").read_text(encoding="utf-8"))
        return layout if isinstance(layout, dict) and layout.get("kind") == "choir" else None
    except Exception:
        return None


def _korean_under_the_staves(items: list[dict], layout: dict | None) -> bool:
    """Are the words to sing on a choir page Korean? Judged where words to sing stand: under each
    sung staff, down to the next staff (see _add_choir_lyrics), and nowhere else.

    The first page of a piece carries a title in two languages, the writers, the publisher's
    lines at the foot and chord names over the piano, all in Latin letters: far more letters
    than a few rows of Korean words, which says nothing about what is sung. Under the staves
    the clearly read Korean syllables must be six or more, and no fewer than the other words
    to sing there (chord names, markings and stray letters are not words: see _to_sing). A page
    sung in English or German has a row of such words under every staff.
    """
    if not layout:
        return False
    korean = others = 0
    for system in layout.get("systems") or []:
        staves = sorted((system.get("sung") or []) + (system.get("piano") or []), key=lambda box: box["top0"])
        for box in system.get("sung") or []:
            height = _staff_height(box)
            under = next((other for other in staves if other["top0"] > box["top0"]), None)
            for item in items:
                if item["score"] < MIN_SCORE or item["right"] < box["x0"] or item["left"] > box["x1"] + height:
                    continue
                cx = (item["left"] + item["right"]) / 2
                y = item.get("y", (item["top"] + item["bottom"]) / 2)
                bottom = _line_at(box, "bottom", cx)
                floor = _line_at(under, "top", cx) if under else bottom + 4 * height
                if not bottom < y < floor or _marking(item["text"]):
                    continue
                if item["score"] >= 0.9:
                    korean += sum(_hangul(ch) for ch in item["text"])
                others += sum(1 for word in item["text"].split() if not any(_hangul(ch) for ch in word) and _to_sing(word))
    return korean >= 6 and korean >= others


def _korean():
    """The reader for Korean words; None when it is not installed."""
    global _korean_reader
    if _korean_reader is None:
        try:
            from rapidocr import RapidOCR
            from rapidocr.utils.typings import LangRec, ModelType, OCRVersion
            _korean_reader = RapidOCR(params={"Rec.lang_type": LangRec.KOREAN, "Rec.ocr_version": OCRVersion.PPOCRV5,
                                              "Rec.model_type": ModelType.MOBILE, **_SETTINGS})
        except Exception:
            _korean_reader = False
    return _korean_reader or None


# The Korean reader's last look at a photo, kept so that a choir page is not looked at twice:
# which file it was, what was read, and whether the Korean reader took the page over.
_last_look: dict = {}


def _file_mark(image_path: str) -> tuple:
    import os
    state = os.stat(image_path)
    return (str(image_path), state.st_size, state.st_mtime_ns)


def _other_size(reader, picture, first: list[dict]) -> list[dict]:
    """Read the photo once more at another size and put both readings together."""
    import cv2
    readings = [first]
    try:
        scale = 1.6 if max(picture.shape[:2]) < 2600 else 0.7
        other = cv2.resize(picture, None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
        readings.append(_boxes(reader(other), scale))
    except Exception:
        pass
    return _merge(readings)


def _staff_bands(picture) -> list[tuple[float, float, float]]:
    """The staves of an upright page, found from its long level lines alone: (top line, bottom
    line, space between two lines), top one first. Nothing on a page whose lines bend or tilt."""
    import cv2
    import numpy as np
    gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY) if picture.ndim == 3 else picture
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    high, wide = ink.shape
    level = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, max(20, wide // 9)), np.uint8))
    rows = np.flatnonzero(np.count_nonzero(level, axis=1) > 0.25 * wide)
    if not len(rows):
        return []
    lines = [float(np.mean(run)) for run in np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1) if len(run)]
    bands = []
    at = 0
    while at + 4 < len(lines):
        gaps = np.diff(lines[at:at + 5])
        space = float(np.median(gaps))
        if 3 <= space <= high / 35 and max(abs(gaps - space)) <= max(1.5, 0.2 * space):
            bands.append((lines[at], lines[at + 4], space))
            at += 5
        else:
            at += 1
    return bands


# The room under a staff where words to sing stand: from a quarter of a space under its bottom
# line down to the next staff, seven spaces at most.
GAP_REACH = 7.0
GAP_PAD = 14  # white between two gaps on the sheet, pixels


def _under_the_staves(reader, picture, wanted=None) -> list[dict]:
    """The Korean words under the staves, read once more with nothing else in sight.

    On a page full of notes the reader passes over a syllable here and there (two or three in a
    hundred on a clean page, at two sizes). The rooms under the staves, cut out and stacked on
    one white sheet, are read in one more look, which costs about as much as the look at another
    size and finds most of what was passed over. Only lines with Korean in them are taken, put
    back where they stand on the page. [] where no staves are found (see _staff_bands)."""
    import numpy as np
    bands = _staff_bands(picture)
    high, wide = picture.shape[:2]
    rooms = []
    for index, (_, bottom, space) in enumerate(bands):
        top = max(0, int(bottom + 0.25 * space))
        end = min(high, int(bottom + GAP_REACH * space),
                  int(bands[index + 1][0] - 0.25 * space) if index + 1 < len(bands) else high)
        if end - top >= 1.5 * space:
            rooms.append((top, end))
    if not rooms:
        return []
    white = np.full((GAP_PAD, wide) + picture.shape[2:], 255, np.uint8)
    pieces, spots, at = [white], [], GAP_PAD
    for top, end in rooms:
        pieces += [picture[top:end], white]
        spots.append((at, at + end - top, top))
        at += end - top + GAP_PAD
    found = []
    for item in _boxes(reader(np.vstack(pieces)), 1.0):
        if item["score"] < MIN_SCORE or not (wanted or (lambda text: any(_hangul(ch) for ch in text)))(item["text"]):
            continue
        spot = next((spot for spot in spots if spot[0] - GAP_PAD / 2 <= item["y"] <= spot[1] + GAP_PAD / 2), None)
        if spot is None:
            continue
        for key in ("top", "bottom", "y"):
            item[key] = round(item[key] + spot[2] - spot[0], 1)
        found.append(item)
    return found


def _with_gaps(reader, picture, items: list[dict], wanted=None) -> list[dict]:
    """A Korean reading of a page, with what one more look under its staves adds (CHOIR_KOREAN_GAPS=0 leaves it out)."""
    import os
    if os.environ.get("CHOIR_KOREAN_GAPS", "1") == "0":
        return items
    try:
        more = _under_the_staves(reader, picture, wanted)
        return _merge([items, more]) if more else items
    except Exception:
        return items


_GAP_HEADING = re.compile(r"^\W*(?:refrain|chorus|verses?|final|fine|coda|soprano|alto|tenor|bass|descant|cantor|all|choir)\b\W*$", re.I)


def with_rooms_under(image_path: str, items: list[dict], staves: list[dict]) -> list[dict]:
    """The words of a page that is not Korean, with what one more look at the rooms under its
    staves adds (CHOIR_WORD_GAPS=0 leaves it out). As _under_the_staves, but the staves are the ones
    the engine found (the lines of a photo are not level enough for _staff_bands), each room set
    level by its staff's tilt. The page's own reading is never changed: a short piece joins a row
    that reading already has, a whole line may stand where there was none, and headings and marks
    are left out. Whoever calls keeps the result only when it fills in (see main._with_more_words):
    a word found is not yet a word under the right note."""
    try:
        import cv2
        import numpy as np
        if _reader is None or len(staves) < 1 or sum(any(_hangul(ch) for ch in item["text"]) for item in items) >= 3:
            return items
        picture = cv2.imread(image_path)
        if picture is None:
            return items
        high, wide = picture.shape[:2]
        staves = sorted(staves, key=lambda box: box["top0"])
        rooms = []  # (slope, where its top line is at x = 0, height)
        for index, box in enumerate(staves):
            run = max(1.0, box["x1"] - box["x0"])
            slope = (box["bottom1"] - box["bottom0"]) / run
            space = (box["bottom0"] - box["top0"] + box["bottom1"] - box["top1"]) / 8
            top = box["bottom0"] - slope * box["x0"] + 0.25 * space
            height = GAP_REACH * space
            if index + 1 < len(staves):
                below = staves[index + 1]
                middle = (box["x0"] + box["x1"]) / 2
                next_top = below["top0"] + (below["top1"] - below["top0"]) / max(1.0, below["x1"] - below["x0"]) * (middle - below["x0"])
                height = min(height, next_top - 0.25 * space - (top + slope * middle))
            if height >= 1.5 * space:
                rooms.append((slope, top, int(height)))
        if not rooms:
            return items
        white = np.full((GAP_PAD, wide) + picture.shape[2:], 255, np.uint8)
        pieces, spots, at = [white], [], GAP_PAD
        for slope, top, height in rooms:
            level = cv2.warpAffine(picture, np.float32([[1, 0, 0], [slope, 1, top]]), (wide, height),
                                   flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=(255, 255, 255))
            pieces += [level, white]
            spots.append((at, at + height, slope, top))
            at += height + GAP_PAD
        found = []
        for item in _boxes(_reader(np.vstack(pieces)), 1.0):
            if item["score"] < MIN_SCORE or not any(ch.isalpha() for ch in item["text"]):
                continue
            spot = next((spot for spot in spots if spot[0] - GAP_PAD / 2 <= item["y"] <= spot[1] + GAP_PAD / 2), None)
            if spot is None:
                continue
            start, _, slope, top = spot
            middle = (item["left"] + item["right"]) / 2
            for key in ("top", "bottom", "y"):
                item[key] = round(item[key] - start + top + slope * middle, 1)
            if item.get("slope") is not None:
                item["slope"] = round(item["slope"] + slope, 4)
            found.append(item)
        # Only what stands where the page's own reading has nothing at all: a line read once is never replaced.
        def free(item: dict) -> bool:
            for other in items:
                if min(item["right"], other["right"]) - max(item["left"], other["left"]) <= 0:
                    continue
                if abs(item["y"] - other["y"]) < 0.8 * max(item["height"], other["height"]):
                    return False
            return True
        # A short piece joins a row the page's own reading already has (and takes its height, so
        # that it is no verse of its own); only a whole line may stand where there was none.
        # Headings and marks are never words to sing.
        added = []
        for item in found:
            text = item["text"].strip()
            if not free(item) or _marking(text) or _direction(text) or _GAP_HEADING.match(text) or text.isupper() and len(text) > 3:
                continue
            near = [other for other in items if abs(other["y"] - item["y"]) < 0.45 * max(item["height"], other["height"])
                    and min(abs(other["left"] - item["right"]), abs(item["left"] - other["right"])) < 12 * item["height"]]
            if near:
                row = min(near, key=lambda other: min(abs(other["left"] - item["right"]), abs(item["left"] - other["right"])))
                shift = row["y"] - item["y"]
                for key in ("top", "bottom", "y"):
                    item[key] = round(item[key] + shift, 1)
                added.append(item)
            elif sum(ch.isalpha() for ch in text) >= 8 and len(text.split()) >= 2:
                added.append(item)
        return items + added
    except Exception:
        return items


def read_text(image_path: str) -> list[dict]:
    """Run the text reader on the photo. Returns [] when it is missing or fails.
    The reader skips a different word or line each time, so the photo is read at two
    sizes and the readings are put together. The usual reader knows no Korean and
    turns it into Chinese signs; when it reports such signs the Korean reader has a
    look, and takes over if the page really is mostly Korean."""
    global _reader
    try:
        import cv2
        if _reader is None:
            from rapidocr import RapidOCR
            _reader = RapidOCR(params=dict(_SETTINGS))
        picture = cv2.imread(image_path)
        if picture is None:
            return []
        reader = _reader
        first = _boxes(reader(picture), 1.0)
        foreign = sum(any("\u4e00" <= ch <= "\u9fff" or _hangul(ch) for ch in item["text"]) for item in first)
        _last_look.clear()
        if foreign >= 3 and (korean := _korean()) is not None:
            try:
                again = _boxes(korean(picture), 1.0)
                taken = _mostly_korean(again)
                if taken:
                    reader, first = korean, again
                _last_look.update(mark=_file_mark(image_path), items=again, taken=taken)
            except Exception:
                pass
        words = _other_size(reader, picture, first)
        if reader is not _reader:  # Korean: one more look under the staves
            words = _with_gaps(reader, picture, words)
        return _row_ends(reader, picture, words)
    except Exception:
        return []


# Strips read together on one sheet: one look costs about as much as a look at a few (a second
# for a page), and more sheets of fewer strips found nothing more on the test pages.
STRIPS_PER_SHEET = 40
SURE_ROW_END = 0.95
ROW_END_LETTERS = 32  # letters smaller than this (pixels high) are made this size for the second look
ROW_END_REACH = 10  # how far right of a row's last word to look, in heights of its letters


# A hole in a row of words worth a second look: wider than this many letter heights (room for a
# syllable and its gaps), and no wider than a measure or so.
HOLE_LEAST = 1.8
HOLE_MOST = 9.0


def _row_ends(reader, picture, items: list[dict]) -> list[dict]:
    """A second look at the end of each row of words that stops well short of the others: the
    reader overlooks a small word standing alone after a gap ("De - o!", the "o!" far to the right
    under the last note). The strip from each such row's last word to where the other rows end is
    cut out with a margin around it; the strips, stacked into one picture, are read in one go, and
    what is found right of a row's last word is added to it."""
    import cv2
    import numpy as np
    try:
        words = [item for item in items if item["score"] >= MIN_SCORE and any(ch.isalpha() for ch in item["text"])]
        if len(words) < 3:
            return items
        usual = median(item["height"] for item in words)
        words = [item for item in words if 0.6 * usual <= item["height"] <= 1.6 * usual]
        if not words:
            return items
        rows: list[list[dict]] = []
        for item in sorted(words, key=lambda item: item["y"]):
            if rows and abs(item["y"] - median(other["y"] for other in rows[-1])) < 0.5 * usual:
                rows[-1].append(item)
            else:
                rows.append([item])
        reach = max(item["right"] for item in words)
        height, width = picture.shape[:2]
        pad = 60
        strips, places = [], []  # places: (row's last word, x0, y0, where the strip starts in the stack)
        stacked = 0
        wanted: list[tuple[dict, int, int, dict | None]] = []  # (the word before, from x, to x, the word after a hole)
        for row in rows:
            last = max(row, key=lambda item: item["right"])
            size = last["height"]
            if last["right"] <= reach - 3 * size:
                # No further than a few words' width: a long strip runs into the music (or, from the words
                # of a neighbouring page at the edge, across the whole page), and the reader then sees
                # nothing small on the sheet at all.
                wanted.append((last, int(max(0, last["left"], last["right"] - 5 * size)),
                               int(min(width, reach + 2 * size, last["right"] + ROW_END_REACH * size)), None))
            # A hole inside a row after a syllable that says more is to come ("mer -   ful": the "ci"
            # between them was overlooked): the hole is looked at again, with the words on both sides.
            in_order = sorted(row, key=lambda item: item["left"])
            for before, after in zip(in_order, in_order[1:]):
                room = after["left"] - before["right"]
                if before["text"].rstrip().endswith(("-", "–")) and HOLE_LEAST * size < room < HOLE_MOST * size:
                    wanted.append((before, int(max(0, before["left"], before["right"] - 5 * size)),
                                   int(min(width, after["right"])), after))
        for last, x0, x1, until in wanted:
            size = last["height"]
            y0, y1 = int(max(0, last["top"] - 0.5 * size)), int(min(height, last["bottom"] + 0.5 * size))
            if x1 - x0 < 2 * size or y1 <= y0:
                continue
            piece = picture[y0:y1, x0:x1]
            # Small letters (a small photo or a screenshot) are made the size the reader reads best,
            # and the margin is plain paper: a copied edge drags notes and stems into stripes.
            grow = max(1.0, ROW_END_LETTERS / max(size, 1.0))
            if grow > 1.0:
                piece = cv2.resize(piece, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC)
            paper = [int(v) for v in np.percentile(piece.reshape(-1, piece.shape[2]), 90, axis=0)]
            strip = cv2.copyMakeBorder(piece, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=paper)
            strips.append(strip)
            places.append((last, x0, y0, stacked, grow, paper, until))
            stacked += strip.shape[0]
        if not strips:
            return items
        read: list[tuple[dict, int]] = []
        for first in range(0, len(strips), STRIPS_PER_SHEET):
            group = range(first, min(len(strips), first + STRIPS_PER_SHEET))
            base = places[first][3]
            end = places[group[-1]][3] + strips[group[-1]].shape[0]
            sheet = np.full((end - base, max(strips[i].shape[1] for i in group), 3), 255, dtype=np.uint8)
            for i in group:
                top = places[i][3] - base
                sheet[top:top + strips[i].shape[0], :strips[i].shape[1]] = strips[i]
                sheet[top:top + strips[i].shape[0], strips[i].shape[1]:] = places[i][5]  # the paper goes on
            read += [(item, base) for item in _boxes(reader(sheet), 1.0)]
        found: list[dict] = []
        for item, base in read:
            item.pop("places", None)
            item["y"] += base
            index = max(i for i, place in enumerate(places) if place[3] <= item["y"])
            last, x0, y0, top, grow, _, until = places[index]
            item["top"] += base
            item["bottom"] += base
            size = last["height"]
            for key in ("left", "right"):
                item[key] = round((item[key] - pad) / grow + x0, 1)
            for key in ("top", "bottom", "y"):
                item[key] = round((item[key] - top - pad) / grow + y0, 1)
            item["height"] = round(item["height"] / grow, 1)
            if until is not None:
                # A hole: the strip is read as one piece with the words on both sides ("mer - ci - ful,").
                # What stands between them in it is the overlooked part, and it stands in the hole.
                said = lambda text: [word for word in re.split(r"[\s\-–]+", text) if word]
                whole, before, after = said(item["text"]), said(last["text"]), said(until["text"])
                inside = whole[len(before):len(whole) - len(after)]
                if (item["score"] >= SURE_ROW_END and inside and whole[:len(before)] == before
                        and whole[len(whole) - len(after):] == after and len(inside) <= 3
                        and all(word.isalpha() for word in inside) and abs(item["y"] - last["y"]) < 0.6 * size):
                    room = until["left"] - last["right"]
                    found.append({**item, "text": " - ".join(inside) + " -", "left": round(last["right"] + 0.2 * room, 1),
                                  "right": round(until["left"] - 0.2 * room, 1), "y": last["y"], "top": last["top"],
                                  "bottom": last["bottom"], "height": last["height"], "slope": None})
                continue
            # Only what is read clearly: a strip of paper with a slur or a mark in it gives stray letters.
            if (item["score"] >= SURE_ROW_END and any(ch.isalpha() for ch in item["text"])
                    and item["left"] > last["right"] + 0.3 * size
                    and abs(item["y"] - last["y"]) < 0.6 * size
                    and not any(_same_words(item, other) for other in items + found)):
                found.append(item)
        return items + found
    except Exception:
        return items


def read_korean_text(image_path: str) -> list[dict] | None:
    """For a choir page with piano, after `read_text`: the Korean reader's words, when the page
    has Korean words that `read_text` did not give. None when what there is should be kept.

    Such a page is full of notes and short of words. The usual reader then sometimes sees no
    sign of Korean at all, so the Korean reader is never asked; or it is asked, and its few
    lines of words are outnumbered by stray letters. So here it is asked in any case, and
    clearly read Korean is enough: a fair share of all that was read, or, when the engine has
    noted where the staves are (the file beside the picture), the words under the sung staves
    (see _korean_under_the_staves). The look `read_text` already had at this photo is used
    again; a page without Korean costs one look at most, and no second reading.
    """
    try:
        import cv2
        korean = _korean()
        if korean is None:
            return None
        picture = cv2.imread(image_path)
        if picture is None:
            return None
        if _last_look.get("mark") == _file_mark(image_path):
            if _last_look["taken"]:
                return None  # the words are the Korean reader's already
            look = _last_look["items"]
        else:
            look = _boxes(korean(picture), 1.0)
            _last_look.clear()
            _last_look.update(mark=_file_mark(image_path), items=look, taken=False)
        if not _mostly_korean(look, crowded=True) and not _korean_under_the_staves(look, _noted_layout(image_path)):
            return None
        return _with_gaps(korean, picture, _other_size(korean, picture, look))
    except Exception:
        return None


def korean_title_lines(image_path: str, items: list[dict]) -> list[dict]:
    """Lines of Korean that the Korean reader saw in its last look at this photo and that the
    words in use do not have, marked `title_only`: only the title is looked for among them.

    A page whose title is Korean and whose other text is not (credits and chord names in
    Latin letters, the piano playing alone) is read with the usual reader, which knows no
    Korean and leaves such a title out altogether ("주 예수 나의 산 소망" above "Living Hope").
    Nothing is read again here: without a look at this very photo there is nothing to add.
    """
    try:
        if _last_look.get("mark") != _file_mark(image_path) or _last_look.get("taken"):
            return []

        def overlap(a: dict, b: dict) -> bool:
            wide = min(a["right"], b["right"]) - max(a["left"], b["left"])
            high = min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])
            return wide > 0 and high > 0.5 * min(a["bottom"] - a["top"], b["bottom"] - b["top"])
        return [{**item, "title_only": True} for item in _last_look.get("items") or []
                if item["score"] >= 0.9 and sum(_hangul(ch) for ch in item["text"]) >= 2
                and not any(overlap(item, other) for other in items)]
    except Exception:
        return []


# The words a page was sent with (a PDF made by a notation program carries them as text).
MAX_GIVEN_ITEMS = 4000
MAX_GIVEN_TEXT = 60
MIN_GIVEN_ITEMS = 6


# Signs of western Europe that real text does use: (c), (R), quotation marks, the degree, "2×" at a repeat...
_MEANT = "©®«»¡¿·°ªº§\u00a0\u00ad×÷"


def _cjk(ch: str) -> bool:
    return _hangul(ch) or "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"


def misdecoded(texts: list[str]) -> bool:
    """Is this text that a PDF gave wrongly, not what is printed? (Same test as in the app, pdfpages.js.)

    Korean stored in an old way comes out as "»ç¶û": signs and accented letters of western
    Europe. Real French or German has such letters too, but few among many plain ones, and
    hardly any of the signs. A sign that stands for "could not be read" (�) says it outright.
    A piece that shows Korean, Chinese or Japanese came out well and says nothing about the
    others: a page may have a good font for its title and a bad one for its words.
    """
    marks = accents = letters = broken = 0
    for text in texts:
        if any(_cjk(ch) for ch in text):
            continue
        for ch in text:
            if ch == "�" or ch < " ":
                broken += 1
            elif ch in _MEANT:
                continue
            elif "\u0080" <= ch <= "¿":
                marks += 1
            elif "À" <= ch <= "ÿ":
                accents += 1
            elif ch.isalpha():
                letters += 1
    foreign = marks + accents
    return broken >= 3 or marks >= 6 or (foreign >= 8 and foreign > 0.3 * (foreign + letters))


def _leftover(text: str) -> bool:
    """One stray piece of wrongly given Korean on a page that is otherwise fine: "´Â", nothing but
    signs and accented letters of western Europe, and not all of them letters."""
    seen = [ch for ch in text if not ch.isspace()]
    return len(seen) >= 2 and all("\u0080" <= ch <= "ÿ" for ch in seen) and any(ch < "À" for ch in seen)


def _own_words(items: list[dict], height: float) -> bool:
    """Are these the words of the page itself, so that the picture need not be read?

    A scanned page may carry one piece of real text (a line at the foot, a stamp, a page
    number) and would then be left without the reading it needs. The words of a page are
    more than a few and lie in the body of the page, not in one strip at its edge.
    """
    body = [item for item in items if any(ch.isalpha() for ch in item["text"])
            and 0.07 * height < item["y"] < 0.93 * height]
    if len(body) < MIN_GIVEN_ITEMS:
        return False
    return max(item["y"] for item in body) - min(item["y"] for item in body) >= 0.08 * height


def given_words(sent: str | None, image_path: str) -> list[dict] | None:
    """The words the app took from a PDF page itself, in the shape read_text gives.

    sent is JSON: {"width", "height", "items": [{"text", "left", "right", "top", "bottom"}]},
    the places in pixels of a picture width x height; they are scaled to the picture that
    arrived. None when nothing usable was sent, or when what was sent does not look like the
    words of the page (see _own_words, misdecoded): then the picture is read as always.
    Whatever is sent is only ever treated as words to show under notes.
    """
    if not sent or len(sent) > 600_000:
        return None
    try:
        import json
        data = json.loads(sent)
        wide, high = float(data["width"]), float(data["height"])
        if not (wide > 0 and high > 0):
            return None
        import cv2
        picture = cv2.imread(image_path)
        if picture is None:
            return None
        fx, fy = picture.shape[1] / wide, picture.shape[0] / high
        items = []
        seen: dict[str, list[dict]] = {}
        for raw in list(data["items"])[:MAX_GIVEN_ITEMS]:
            text = " ".join(str(raw["text"]).split())[:MAX_GIVEN_TEXT]
            left, right = float(raw["left"]) * fx, float(raw["right"]) * fx
            top, bottom = float(raw["top"]) * fy, float(raw["bottom"]) * fy
            if not text or not all(map(math.isfinite, (left, right, top, bottom))) or right <= left or bottom <= top:
                continue
            # Bold is sometimes made by printing the same text twice, a hair apart: one of the two is enough.
            near = 0.25 * (bottom - top)
            if any(abs(left - other["left"]) <= near and abs(top - other["top"]) <= near for other in seen.get(text, [])):
                continue
            item = {"text": text, "score": 1.0, "left": left, "right": right, "top": top, "bottom": bottom,
                    "y": (top + bottom) / 2, "height": bottom - top, "slope": 0.0 if right - left >= 40 else None,
                    "given": True}
            seen.setdefault(text, []).append(item)
            items.append(item)
        if misdecoded([item["text"] for item in items]) or not _own_words(items, picture.shape[0]):
            return None
        if any(_cjk(ch) for item in items for ch in item["text"]):
            # Too few of them to refuse the page; they are still not words to sing.
            items = [item for item in items if not _leftover(item["text"])]
        return items
    except Exception:
        return None


def share_with_alto(song: dict) -> dict:
    """On a hymnal choir page (parts S, A, T, B) the alto sings the soprano's words: every alto
    note that starts together with a soprano note carrying words gets them too. Words the alto
    already has are kept."""
    parts = {part["id"]: part for part in song.get("parts", [])}
    soprano, alto = parts.get("S"), parts.get("A")
    if not soprano or not alto:
        return song
    words = {note["onset"]: note["lyrics"] for note in soprano["notes"] if note.get("lyrics")}
    for note in alto["notes"]:
        if not note.get("lyrics") and note["onset"] in words and note.get("tie") not in ("stop", "continue"):
            note["lyrics"] = dict(words[note["onset"]])
    return song

