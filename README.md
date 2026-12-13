# choir-notes-server

The score-reading server used by **ChoirNote: Choir Practice**, an Android app for choir singers. It takes a photo of a page of
sheet music (or a page of a PDF turned into a picture) and returns the notes, parts and words it
reads, so the app can play each voice part.

It is built on [homr](https://github.com/liebharc/homr) (optical music recognition) and
[RapidOCR](https://github.com/RapidAI/RapidOCR) (text), and is published under the
**GNU Affero General Public License v3.0**, the licence of homr. See `LICENSE`.

## Run it

    cp .env.example .env        # then put your own long secret in CHOIR_API_KEY
    docker compose up -d --build

The server listens on port 8000.

- `GET /health` — is it up
- `POST /analyze` — form field `photo`, header `X-API-Key`: read a page
- `POST /layout` — form field `photo`, header `X-API-Key`: a quick look for song headings on a page

A machine with 4 CPU cores and 16 GB of memory is enough.

## Tests

    pip install -r requirements.txt -r requirements-dev.txt
    python -m pytest -q

The tests here use drawn or made-up pictures and scores only. Tests that use photos of real,
copyrighted pages are kept out of this repository.

`poc_accompaniment/` measures how well the piano part of choir pages is read, on public-domain
pieces; it is not part of the server.
