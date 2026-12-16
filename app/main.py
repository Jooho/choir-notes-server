"""Sheet-music photo -> four-part practice data.

One request, one answer: the phone uploads a photo, gets back everything it
needs, and the photo is deleted. Nothing is kept on this machine.
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.middleware.body_limit import RequestBodyLimitMiddleware

from .convert import musicxml_to_song, without_note_from_open_tie
from .headings import find_headings
from .oddities import look as odd_readings
from .signs import without_agreed_lengths, without_section_edges
from .page import tidy_title, words_to_sing
from .regroup import misgrouped, well_grouped
from .signs import find_signs
from .lyrics import (_marking, add_lyrics, given_words, korean_title_lines, read_korean_text, read_text, share_with_alto, with_rooms_under,
                     staff_labels, straighten, words_between_staves)

API_KEY = os.environ.get("CHOIR_API_KEY", "")
MAX_UPLOAD_BYTES = int(os.environ.get("CHOIR_MAX_UPLOAD_MB", "20")) * 1024 * 1024
TIMEOUT_SECONDS = int(os.environ.get("CHOIR_TIMEOUT_SECONDS", "600"))
# All the reading of one page together (the reading again in pairs or upright included) stops after this.
# A page usually takes 15 to 60 seconds; this only ends one that holds the server for nothing.
PAGE_SECONDS = int(os.environ.get("CHOIR_PAGE_SECONDS", "120"))
# The whole request may be a little larger than the photo: the form around it and a PDF page's words.
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 2 * 1024 * 1024
# Only the app's own pages may call from a web view (on a phone the app calls without one).
CORS_ORIGINS = [o.strip() for o in os.environ.get(
    "CHOIR_CORS_ORIGINS", "http://localhost,https://localhost,capacitor://localhost").split(",") if o.strip()]
READ_LYRICS = os.environ.get("CHOIR_LYRICS", "1") != "0"
# Cut the photo to its page and wipe out what shows through from the other side before reading it
# (see tidy.py). Off unless asked for.
TIDY = os.environ.get("CHOIR_TIDY", "0") == "1"
MAX_PIXELS = int(os.environ.get("CHOIR_MAX_MEGAPIXELS", "60")) * 1_000_000
MAX_WAITING = int(os.environ.get("CHOIR_MAX_WAITING", "8"))
# The app's access code is in every copy of the app, so it stops nobody who wants in.
# What protects the server is this: how many photos one internet address may send in an hour (0 = no limit).
MAX_PER_HOUR = int(os.environ.get("CHOIR_MAX_PER_HOUR", "60"))
# A phone that says which one it is (a made-up number of its own, X-Device) is counted by itself with
# the number above, so that people who share one address (a church's Wi-Fi) do not use up each
# other's share. Anyone can make up such numbers, so the address keeps a count of its own as well:
# this many photos an hour from all its phones together (0 = no limit).
ADDRESS_PER_HOUR = int(os.environ.get("CHOIR_ADDRESS_PER_HOUR", "300"))
# The quick look at a page before it is read (POST /layout) costs a second or two and is counted
# apart: a person crops a page or two for every photo that is read (0 = no limit).
# One more look at the rooms under the staves for words the first reading passed over (0 = off).
WORD_GAPS = os.environ.get("CHOIR_WORD_GAPS", "1") != "0"
LAYOUT_PER_HOUR = int(os.environ.get("CHOIR_LAYOUT_PER_HOUR", "600"))
LAYOUT_MAX_WAITING = int(os.environ.get("CHOIR_LAYOUT_MAX_WAITING", "8"))
# The looks run one at a time on a thread of their own: waiting looks never take the threads
# the reading of photos (and its text reader) runs on.
_looker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="layout")
# Maintenance: the server stays up and says so, but takes no photos.
# Either start it with CHOIR_MAINTENANCE=1, or create this file while it runs (and delete it afterwards).
# What the app shows meanwhile can be written into the file (or CHOIR_MAINTENANCE_MESSAGE):
# plain text for everyone, or one line per language: "ko: ...", "en: ...", "es: ...".
MAINTENANCE = os.environ.get("CHOIR_MAINTENANCE", "0") == "1"
MAINTENANCE_MESSAGE = os.environ.get("CHOIR_MAINTENANCE_MESSAGE", "")
MAINTENANCE_FILE = Path(os.environ.get("CHOIR_MAINTENANCE_FILE", "/tmp/choir-maintenance"))
ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
log = logging.getLogger("choir")
if not log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False

app = FastAPI(title="ChoirNote server", docs_url=None, redoc_url=None, openapi_url=None)


class Gate:
    """Looks at a photo's key and size before a single byte of it is taken in: a stranger's
    upload, or one too large, is turned away at the door instead of after it was received."""

    GUARDED = {"/analyze", "/layout"}

    def __init__(self, app) -> None:
        self.app = app
        self.limited = RequestBodyLimitMiddleware(app, max_body_size=MAX_BODY_BYTES)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") not in self.GUARDED:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        refusal = None
        if not API_KEY:
            refusal = (503, "The server has no CHOIR_API_KEY set. Set one and restart.")
        elif not hmac.compare_digest(headers.get("x-api-key", "").encode(), API_KEY.encode()):
            refusal = (401, "Wrong or missing X-API-Key.")
        else:
            try:
                if int(headers.get("content-length", "0")) > MAX_BODY_BYTES:
                    refusal = (413, "The photo is too large.")
            except ValueError:
                refusal = (400, "Bad request.")
        if refusal:
            # Connection: close, so the server does not wait to read a body it refused.
            response = JSONResponse({"detail": refusal[1]}, status_code=refusal[0], headers={"Connection": "close"})
            return await response(scope, receive, send)
        # Sent without a stated size: counted while it arrives, and stopped once too large.
        await self.limited(scope, receive, send)


app.add_middleware(Gate)
# The phone app calls the server natively; only a web view (testing in a browser) needs this.
# Every analysis still needs the secret key.
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["X-API-Key", "X-Device"])
# An old home computer can only afford one analysis at a time (about 1.6 GB of memory each).
_one_at_a_time = asyncio.Lock()
_waiting = 0  # photos in this server: the one being read and those in line behind it
_recent: deque[float] = deque(maxlen=10)  # how long the last photos took, in seconds


_asked: dict[str, deque[float]] = {}  # internet address -> when its recent photos arrived
_looked: dict[str, deque[float]] = {}  # the same for the quick looks (POST /layout)
_phones: dict[str, deque[float]] = {}  # the same for each phone that said which one it is (see _device)
_shared: dict[str, deque[float]] = {}  # ... and for the address such phones share
_last_sweep = float("-inf")  # when quiet addresses were last forgotten
_layout_waiting = 0  # quick looks in this server now


def _caller(request: Request) -> str:
    """The phone's address. Behind a tunnel or proxy the real one is in a header."""
    for name in ("cf-connecting-ip", "x-real-ip"):
        if request.headers.get(name):
            return _network(request.headers[name].strip())
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return _network(forwarded.split(",")[0].strip())
    return _network(request.client.host) if request.client else "unknown"


def _network(address: str) -> str:
    """The address as it is counted. A home or a phone has one address of the old kind, but of the
    new kind (IPv6) a whole network of them (a /64) to choose from: counted one by one, a new one for
    every photo would never reach the limit. So those are counted by their network."""
    try:
        found = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return address[:64]
    if found.version == 6:
        if found.ipv4_mapped:
            return str(found.ipv4_mapped)
        return str(ipaddress.ip_network(f"{found}/64", strict=False).network_address) + "/64"
    return str(found)


_DEVICE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _device(request: Request) -> str | None:
    """The made-up number a phone sends to be counted by itself (X-Device); None when it sends none
    (an app before 1.1.18) or something else. It says nothing about the phone or its owner, is kept
    in memory only and forgotten after an hour, like the address."""
    sent = request.headers.get("x-device", "")
    return sent if _DEVICE.match(sent) else None


def _had_its_share(request: Request, now: float | None = None) -> bool:
    """Counts this photo; true when no more are taken this hour. A phone that says which one it is
    has its own share and its address a larger one for all its phones; any other is counted by its
    address alone, as always."""
    address, phone = _caller(request), _device(request)
    if phone is None:
        return _over_limit(address, now)
    if _over_limit(phone, now, book=_phones):
        return True
    return _over_limit(address, now, book=_shared, limit=ADDRESS_PER_HOUR)


def _over_limit(address: str, now: float | None = None, book: dict | None = None, limit: int | None = None) -> bool:
    """Counts this photo for the address; true when it has had its share for the hour.
    `book` and `limit`: another count kept apart (the quick looks), instead of the photos read."""
    book = _asked if book is None else book
    limit = MAX_PER_HOUR if limit is None else limit
    if limit <= 0:
        return False
    now = time.monotonic() if now is None else now
    times = book.setdefault(address, deque())
    while times and now - times[0] > 3600:
        times.popleft()
    if len(times) >= limit:
        return True
    times.append(now)
    _forget_quiet(now)
    return False


def _forget_quiet(now: float) -> None:
    """Forgets addresses quiet for an hour, at most once a minute: the privacy policy says about one hour."""
    global _last_sweep
    if now - _last_sweep < 60:
        return
    _last_sweep = now
    for book in (_asked, _looked, _phones, _shared):
        for key in [k for k, v in book.items() if not v or now - v[-1] > 3600]:
            del book[key]


def _maintenance() -> bool:
    return MAINTENANCE or MAINTENANCE_FILE.exists()


def _messages() -> dict:
    """The owner's own words for why no photos are taken: {"all": text} or {"ko": text, "en": text, ...}."""
    text = MAINTENANCE_MESSAGE
    try:
        if MAINTENANCE_FILE.exists():
            text = MAINTENANCE_FILE.read_text(encoding="utf-8", errors="replace")[:2000] or text
    except OSError:
        pass
    messages: dict[str, str] = {}
    plain: list[str] = []
    for line in text.replace("\\n", "\n").splitlines():
        line = line.strip()
        language, colon, rest = line.partition(":")
        if colon and len(language) == 2 and language.isalpha() and language.islower() and rest.strip():
            messages[language] = rest.strip()[:400]
        elif line:
            plain.append(line)
    if plain:
        messages["all"] = " ".join(plain)[:400]
    return messages


def _load() -> dict:
    """How busy this server is. A balancer in front of several servers can read the same numbers."""
    running = 1 if _one_at_a_time.locked() else 0
    average = round(sum(_recent) / len(_recent), 1) if _recent else 60.0
    state = "maintenance" if _maintenance() else "busy" if _waiting >= MAX_WAITING else "ok"
    return {
        **({"messages": _messages()} if state == "maintenance" and _messages() else {}),
        "state": state,  # ok | busy | maintenance
        "running": running,
        "waiting": max(0, _waiting - running),
        "maxWaiting": MAX_WAITING,
        "averageSeconds": average,
        "waitSeconds": round(_waiting * average),  # before a photo sent now would start
    }


def _refuse(status: int, reason: str, message: str, retry_after: int) -> JSONResponse:
    """A refusal the app can tell apart: `reason` is busy or maintenance."""
    return JSONResponse(
        {"detail": message, "reason": reason, "retryAfter": retry_after, **({"messages": _messages()} if reason == "maintenance" else {})},
        status_code=status, headers={"Retry-After": str(retry_after)},
    )


def _picture_kind(head: bytes) -> str | None:
    """The kind of picture, told from its first bytes and not from its name."""
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP"
    return None


def _check_picture(image: Path) -> None:
    """Only real JPG, PNG and WEBP pictures of a sensible size reach the recognition engine."""
    with image.open("rb") as file:
        kind = _picture_kind(file.read(16))
    if kind is None:
        raise HTTPException(415, "Send a JPG, PNG or WEBP photo.")
    from PIL import Image
    try:
        with Image.open(image, formats=[kind]) as picture:  # reads the header only
            width, height = picture.size
    except Exception:
        raise HTTPException(415, "Send a JPG, PNG or WEBP photo.")
    if width * height > MAX_PIXELS:
        raise HTTPException(413, "The photo is too large.")


def _tidied(image: Path, framed: bool = False) -> Path:
    """The tidied picture of a photo (see tidy.py), or the photo itself when that fails: tidying
    never fails a reading. `framed`: the person marked the music themselves; nothing is cut away."""
    try:
        from .tidy import tidy
        target = image.with_name("tidy.png")
        if tidy(str(image), str(target), framed):
            return target
    except Exception as error:
        log.warning("could not tidy the photo, reading it as it is: %s", error)
    return image


def _check_key(sent: str | None) -> None:
    if not API_KEY:
        raise HTTPException(503, "The server has no CHOIR_API_KEY set. Set one and restart.")
    if not sent or not hmac.compare_digest(sent.encode(), API_KEY.encode()):
        raise HTTPException(401, "Wrong or missing X-API-Key.")


def _left(deadline: float | None) -> float:
    """Seconds this page may still take; turns the page away once its time is up."""
    if deadline is None:
        return TIMEOUT_SECONDS
    left = deadline - time.monotonic()
    if left <= 0:
        raise HTTPException(504, "Reading the score took too long. Try a smaller or clearer photo.")
    return min(TIMEOUT_SECONDS, left)


async def _run_engine(image: Path, deadline: float | None = None) -> Path:
    """Read the photo; when the staves were tied together wrongly, read it once more in pairs."""
    result = await _run_engine_once(image, deadline=deadline)
    if _read_layout(result) or _read_hymn(result):
        return result  # a choir page with piano, or a hymnal page: its staves were grouped on purpose
    loop = asyncio.get_running_loop()
    if not await loop.run_in_executor(None, misgrouped, str(result)):
        return result
    first = result.read_text(encoding="utf-8")
    try:
        again = await _run_engine_once(image, pairs=True, deadline=deadline)
        if await loop.run_in_executor(None, well_grouped, str(again)):
            log.info("staves were grouped in threes; read again in pairs")
            return again
    except HTTPException as error:
        if error.status_code != 422:
            raise
    result.write_text(first, encoding="utf-8")  # the second reading was no better
    return result


async def _run_engine_once(image: Path, pairs: bool = False, deadline: float | None = None) -> Path:
    """Run the recognition engine as its own program; it writes a .musicxml next to the image.

    It is started through reader.py, which leaves the engine alone on a hymn page and, on a
    choir page with piano, writes the sung staves only, a .layout.json and, for the piano,
    a .piano.musicxml of its own (see _piano_file)."""
    program = [str(Path(__file__).with_name("engine.py" if pairs else "reader.py"))]
    limit = _left(deadline)
    process = await asyncio.create_subprocess_exec(
        sys.executable, *program, str(image), "--no-title",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), limit)
    except (asyncio.TimeoutError, asyncio.CancelledError) as error:
        # The engine is stopped and waited for: it holds a lot of memory, and the next photo must not start beside it.
        if process.returncode is None:
            process.kill()
            await asyncio.shield(process.wait())
        if isinstance(error, asyncio.CancelledError):
            raise
        log.info("a page took longer than it may; stopped reading it")
        raise HTTPException(504, "Reading the score took too long. Try a smaller or clearer photo.")
    result = image.with_suffix(".musicxml")
    if process.returncode != 0 or not result.exists():
        # The details stay in the server's own log; the phone only needs to know it did not work.
        log.warning("engine failed: %s", (stderr.decode(errors="replace").strip().splitlines()[-1:] or ["no details"])[0][:300])
        raise HTTPException(422, "Could not read a score from this photo.")
    return result


def _layout_file(musicxml: Path) -> Path:
    return musicxml.with_suffix(".layout.json")


def _read_layout(musicxml: Path) -> dict | None:
    """What reader.py noted about a choir page with piano; None for every other page.
    It lies next to the .musicxml, so it always belongs to the picture that was really read
    (the upright one when the photo was turned first)."""
    try:
        layout = json.loads(_layout_file(musicxml).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return layout if isinstance(layout, dict) and layout.get("kind") == "choir" else None


def _read_hymn(musicxml: Path) -> dict | None:
    """What reader.py noted about a hymnal page it grouped itself (see page.py); None for every other page."""
    try:
        layout = json.loads(_layout_file(musicxml).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return layout if isinstance(layout, dict) and layout.get("kind") == "hymn" else None


def _top_staves(musicxml: Path) -> list:
    """Where the staves of every line of music lie in the picture (top one first), as reader.py noted it:
    signs such as "Final" and "D.C." are looked for just above these (see signs.py)."""
    try:
        layout = json.loads(_layout_file(musicxml).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(layout, dict):
        return []
    if layout.get("kind") == "hymn":
        return [sorted(system["sung"], key=lambda box: box["top0"]) for system in layout.get("systems") or [] if system.get("sung")]
    return list(layout.get("staves") or []) if layout.get("kind") == "plain" else []


def _note_words(image: Path, words: list[dict]) -> None:
    """Leaves the words read off a picture next to it, for reader.py: the names printed beside
    the staves ("Descant", "Melody") say which staves are sung. Deleted with the picture."""
    try:
        image.with_suffix(".words.json").write_text(json.dumps(
            [{key: word[key] for key in ("text", "left", "right", "top", "bottom", "score") if key in word}
             for word in words if isinstance(word, dict)]), encoding="utf-8")
    except (OSError, TypeError, ValueError, KeyError):
        pass


def _piano_file(musicxml: Path) -> str | None:
    """The file reader.py wrote for the piano under the choir, when it read one (see reader.py)."""
    piano = musicxml.with_suffix(".piano.musicxml")
    return str(piano) if piano.exists() else None


def _every_staff(musicxml: Path) -> list[dict]:
    """Every staff of the page as reader.py noted it, top one first (with its bend, see lyrics.py)."""
    try:
        layout = json.loads(_layout_file(musicxml).read_text(encoding="utf-8"))
        if layout.get("kind") == "hymn":
            found = [box for system in layout.get("systems") or [] for box in (system.get("sung") or []) + (system.get("dropped") or [])]
        else:
            found = list(layout.get("staves") or []) if layout.get("kind") == "plain" else []
        return sorted(found, key=lambda box: box["top0"])
    except Exception:
        return []


def _read_seen(musicxml: Path, words: list[dict]) -> dict | None:
    """For a page that is not a choir page with piano: what is needed to tell a piano piece with
    no singers from a hymn (see piano_solo in layout.py). reader.py noted how the staves are
    joined and where they lie; the words of the page say whether anything is sung between them.
    None when nothing was noted, or no text at all was read off the page (then the reader may
    simply have failed): the page is a hymn as always."""
    if not words:
        return None
    try:
        noted = json.loads(_layout_file(musicxml).read_text(encoding="utf-8"))
        if not isinstance(noted, dict) or noted.get("kind") != "plain":
            return None
        return {"joins": noted["joins"], "words": words_between_staves(noted["staves"], words)}
    except Exception:
        return None


def _make_song(musicxml: Path, layout: dict | None, words: list[dict], kind: str | None = None) -> dict:
    """The engine's answer made into the song the app plays, with its words. Heavy work for the
    processor: run beside the server's own thread, so other requests are answered meanwhile."""
    try:
        # Without a text reader nobody knows whether words stand between the staves: no guess then.
        seen = _read_seen(musicxml, words) if READ_LYRICS and not layout else None
        hymn = None if layout else _read_hymn(musicxml)
        song = musicxml_to_song(str(musicxml), layout, seen, _piano_file(musicxml) if layout else None,
                                hymn=hymn, kind=kind)
    except Exception as error:  # the engine wrote something music21 cannot make sense of
        log.warning("could not understand the engine's answer: %s", error)
        raise HTTPException(422, "The score was read but could not be understood.")
    choir = song.get("layout") == "choir"
    # A page of a choir piece may show the choir resting all the way: that is still a page of the song.
    if not any(part["notes"] for part in song["parts"]) and not (choir and song["measures"]):
        raise HTTPException(422, "No notes were found in this photo.")
    song["musicxml"] = musicxml.read_text(encoding="utf-8")
    if choir:
        try:  # the names printed left of the staves ("S", "B"); never worth failing for
            for staff, label in zip(song["staves"], staff_labels(layout, [w for w in words if not w.get("title_only")])):
                staff["label"] = label
        except Exception:
            pass
    if song.get("problems"):  # a measure in another time that every singer fills alike is no finding
        song["problems"] = without_agreed_lengths(song["problems"], song.get("parts") or [])
    try:  # repeat signs, endings, "to Verses", "D.C.": told to the app, which works out the order
        signs = find_signs(song["musicxml"], [w for w in words if not w.get("title_only")], _top_staves(musicxml))
        if signs:
            song["signs"] = signs
            song["problems"] = without_section_edges(song.get("problems") or [], signs)
    except Exception:  # never worth losing the page for
        pass
    try:
        if hymn:  # a hymnal page: names, marks, credits and a descant's words are no words to sing
            # Marks printed among the words ("p", "rit.", "e dim."): not words either.
            words = [word for word in words_to_sing(words, hymn) if not _marking(word.get("text", ""))]
        # On a hymnal page reader.py grouped itself every part is a staff of its own: the words
        # between the upper and the lower staff of a choir system belong to the upper one.
        add_lyrics(song, song["musicxml"], words, layout if choir else None,
                   parts_as_staves=bool(hymn and hymn.get("voices") in ("choir", "parts")),
                   staves=None if choir else _every_staff(musicxml))
        if hymn and hymn.get("voices") == "choir":
            share_with_alto(song)
    except Exception:  # words are a bonus; the notes are what matters
        pass
    try:  # a tie that comes from nowhere, read as a note of its own (where an ending begins)
        song = without_note_from_open_tie(song)
    except Exception:
        pass
    try:  # readings that look wrong, said so the app can show where to look (docs/api.md, doubts)
        known = {(doubt["measure"], doubt.get("reason")) for doubt in song.get("doubts", [])}
        found = [doubt for doubt in odd_readings(song, hymn or layout) if (doubt["measure"], doubt["reason"]) not in known]
        if found:
            song["doubts"] = sorted(song.get("doubts", []) + found, key=lambda doubt: doubt["measure"])
    except Exception:  # only a warning: never worth losing the page for
        pass
    song["title"] = tidy_title(song.get("title")) or ""
    return song


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "busy": _one_at_a_time.locked(), **_load()}


@app.post("/analyze")
async def analyze(request: Request, photo: UploadFile = File(...), words: str | None = Form(default=None),
                  framed: str | None = Form(default=None), kind: str | None = Form(default=None), x_api_key: str | None = Header(default=None)) -> dict:
    global _waiting
    _check_key(x_api_key)
    # Said before any work is done, so the app can tell the person at once.
    if _maintenance():
        return _refuse(503, "maintenance", "The server is being looked after. Try again later.", 600)
    if _waiting >= MAX_WAITING:
        log.info("turned a photo away: %d already here", _waiting)
        return _refuse(429, "busy", "Too many photos are waiting. Try again in a few minutes.", max(30, min(600, round(_load()["averageSeconds"]))))
    if _had_its_share(request):
        log.info("turned a photo away: this address has had %d in the last hour", MAX_PER_HOUR)
        return _refuse(429, "limit", "Too many photos from this address. Try again in an hour.", 3600)
    suffix = Path(photo.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(415, "Send a JPG, PNG or WEBP photo.")

    workdir = Path(tempfile.mkdtemp(prefix="choir-"))
    try:
        image = workdir / f"photo{suffix}"
        size = 0
        with image.open("wb") as out:
            while chunk := await photo.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "The photo is too large.")
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, "The photo is empty.")

        _check_picture(image)
        # Said at once: the usual request line only appears when the answer is sent.
        log.info("photo received (%.1f MB), reading it now; %d waiting before it", size / 1e6, _waiting)

        if _waiting >= MAX_WAITING:  # others arrived while this photo was being received
            return _refuse(429, "busy", "Too many photos are waiting. Try again in a few minutes.", max(30, min(600, round(_load()["averageSeconds"]))))
        started = time.monotonic()
        sent_words = words
        words: list[dict] = []
        _waiting += 1
        try:
            async with _one_at_a_time:
                began = time.monotonic()
                deadline = began + PAGE_SECONDS  # all the reading of this page together
                loop = asyncio.get_running_loop()
                upright = None
                read_image = image  # the picture the engine really read: words and layout belong to it
                # A page drawn from a PDF may come with its words as text: exact, where reading them
                # off the picture is not. Such a page is upright already, and nothing is read from it.
                if TIDY and not sent_words:  # words that came with a page belong to that very picture
                    # (`framed`: the person marked the music on the photo in the app; it is read as it is.)
                    image = await loop.run_in_executor(None, _tidied, image, framed == "1")
                given = given_words(sent_words, str(image)) if READ_LYRICS else None
                if given:
                    words = given
                    log.info("the page came with its words (%d pieces of text)", len(given))
                elif READ_LYRICS:
                    # The words are read by a second, smaller reader; it never fails the analysis.
                    # Its lines also show how far the photo is tilted: a page turned upright
                    # is read much better, notes and words alike.
                    words = await loop.run_in_executor(None, read_text, str(image))
                    upright = await loop.run_in_executor(None, straighten, str(image), words)
                _note_words(image, words)
                if upright:
                    try:
                        # Read before the notes: the names beside the staves help to group them.
                        _left(deadline)
                        upright_words = await loop.run_in_executor(None, read_text, upright)
                        _note_words(Path(upright), upright_words)
                        musicxml = await _run_engine(Path(upright), deadline)
                        words = upright_words
                        read_image = Path(upright)
                        log.info("photo was tilted; turned it upright first")
                    except HTTPException as error:
                        if error.status_code != 422:
                            raise
                        musicxml = await _run_engine(image, deadline)
                else:
                    musicxml = await _run_engine(image, deadline)
                layout = _read_layout(musicxml)
                if layout and READ_LYRICS and not given and deadline - time.monotonic() > 5:
                    # A choir page is full of notes and short of words, and the usual reader then
                    # sometimes misses that the words are Korean. The Korean reader is asked
                    # directly; on a page without Korean that is one look, and the words stay.
                    korean = await loop.run_in_executor(None, read_korean_text, str(read_image))
                    if korean:
                        words = korean
                    else:  # a Korean title over a page of other words: kept to find the title by
                        words = words + korean_title_lines(str(read_image), words)
                _recent.append(time.monotonic() - began)
        finally:
            _waiting -= 1
        song = await asyncio.get_running_loop().run_in_executor(None, _make_song, musicxml, layout, words, kind if kind in ("piano", "sing") else None)
        if WORD_GAPS and READ_LYRICS and not given and not layout and deadline - time.monotonic() > 10:
            song = await asyncio.get_running_loop().run_in_executor(None, _with_more_words, song, musicxml, words, read_image, kind if kind in ("piano", "sing") else None)
        if given and _no_words_hung(song) and deadline - time.monotonic() > 10:
            # The page came with its words, and none of them stands under a note: its words to
            # sing were not among them (Korean in a font the PDF cannot name letter by letter
            # comes out as nothing, while chord names and "Pno." come out well). The picture has
            # them all: it is read like a photo, and that reading is kept when it does give words.
            song = await _read_off_the_picture(song, musicxml, layout, read_image, kind if kind in ("piano", "sing") else None)
        song["analysisSeconds"] = round(time.monotonic() - started, 1)
        log.info("photo read in %.1f s", song["analysisSeconds"])
        return song
    finally:
        # The photo and everything derived from it leave this machine with the answer.
        shutil.rmtree(workdir, ignore_errors=True)


def _with_more_words(song: dict, musicxml: Path, words: list[dict], image: Path, kind: str | None) -> dict:
    """The song with what one more look at the rooms under the staves adds to its words, when that
    only fills in: more syllables, no new line of words, no note more that carries two (a word
    found is kept only where it also finds its note). Else the song as it was."""
    try:
        more = with_rooms_under(str(image), words, _every_staff(musicxml))
        if len(more) == len(words):
            return song
        again = _make_song(musicxml, None, more, kind)

        def told(one: dict) -> tuple[int, int]:
            texts = [text for part in one.get("parts") or [] for note in part["notes"] for text in (note.get("lyrics") or {}).values()]
            return len(texts), sum(1 for text in texts if len(text.split()) >= 2)

        (before, crowded), (after, crowded_now) = told(song), told(again)
        if after > before and crowded_now <= crowded and again.get("verses") == song.get("verses"):
            again["title"], again["tempo"] = song.get("title", ""), song.get("tempo", again.get("tempo"))
            log.info("one more look under the staves: %d more syllables", after - before)
            return again
    except Exception:
        pass
    return song


def _no_words_hung(song: dict) -> bool:
    """A song to sing without a single word under its notes."""
    return song.get("layout") != "piano" and not any(note.get("lyrics") for part in song.get("parts") or []
                                                     for note in part.get("notes") or [])


async def _read_off_the_picture(song: dict, musicxml: Path, layout: dict | None, image: Path, kind: str | None) -> dict:
    """The song made once more with the words read off the picture; the song as it was when that gives no words either."""
    loop = asyncio.get_running_loop()
    try:
        words = await loop.run_in_executor(None, read_text, str(image))
        if layout:
            words = await loop.run_in_executor(None, read_korean_text, str(image)) or words
        if not words:
            return song
        again = await loop.run_in_executor(None, _make_song, musicxml, layout, words, kind)
    except Exception as error:  # never worth losing the page for
        log.warning("the words could not be read off the picture: %s", error)
        return song
    if _no_words_hung(again):
        return song
    for exact in ("title", "tempo"):  # what the page's own text said stays
        if song.get(exact):
            again[exact] = song[exact]
    log.info("the words that came with the page held none to sing; read them off the picture instead")
    return again


def _no_headings(image: Path) -> dict:
    """The answer for a page the heading reader could not look at: only its upright size."""
    from PIL import Image, ImageOps
    try:
        with Image.open(image) as opened:
            width, height = ImageOps.exif_transpose(opened).size
    except Exception:
        raise HTTPException(415, "Send a JPG, PNG or WEBP photo.")
    return {"headings": [], "height": int(height), "width": int(width)}


@app.post("/layout")
async def page_layout(request: Request, photo: UploadFile = File(...), x_api_key: str | None = Header(default=None)) -> dict:
    """A quick look at a page before it is read: where the songs on it begin (hymn number and
    title), so the app can offer to cut a page that holds two songs. No notes are read; it takes
    a second or two, and is counted apart from the photos read (CHOIR_LAYOUT_PER_HOUR)."""
    global _layout_waiting
    _check_key(x_api_key)
    if _maintenance():
        return _refuse(503, "maintenance", "The server is being looked after. Try again later.", 600)
    if _layout_waiting >= LAYOUT_MAX_WAITING:
        return _refuse(429, "busy", "Too many photos are waiting. Try again in a moment.", 10)
    if _over_limit(_caller(request), book=_looked, limit=LAYOUT_PER_HOUR):
        return _refuse(429, "limit", "Too many photos from this address. Try again in an hour.", 3600)
    suffix = Path(photo.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(415, "Send a JPG, PNG or WEBP photo.")
    workdir = Path(tempfile.mkdtemp(prefix="choir-look-"))
    _layout_waiting += 1
    try:
        image = workdir / f"photo{suffix}"
        size = 0
        with image.open("wb") as out:
            while chunk := await photo.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "The photo is too large.")
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, "The photo is empty.")
        _check_picture(image)
        began = time.monotonic()
        try:
            found = await asyncio.get_running_loop().run_in_executor(_looker, find_headings, str(image))
        except Exception as error:  # a picture the reader cannot open: no headings, never a failure
            log.warning("could not look at a page: %s", error)
            found = await asyncio.get_running_loop().run_in_executor(_looker, _no_headings, image)
        log.info("looked at a page in %.1f s: %d heading(s)", time.monotonic() - began, len(found["headings"]))
        return found
    finally:
        _layout_waiting -= 1
        shutil.rmtree(workdir, ignore_errors=True)
