# Measuring how well the piano under the choir is read

The server reads the piano's two staves of a choir page and sends them as `accompaniment`
(see `docs/accompaniment-format.md`). This folder measures that on public-domain pieces whose
true notes are known (music21's own collection). It is not part of the server: the Docker
image does not hold it, and the tests do not need it.

    pip install verovio            # only for drawing the pages
    mkdir -p pages read
    python3 render.py              # pages/<piece>-<n>.svg, drawn by Verovio, and pages/info.json
    node topng.mjs                 # pages/*.png (2100 x 2970); needs playwright
    cp pages/*.png read/
    for f in read/*.png; do python3 ../app/reader.py "$f" --no-title; done
    python3 compare.py read        # page by page against the true notes

`compare.py` asks `app/convert.py` for the answer the server would give and counts a piano
note as found when the right key starts at the right place of the right measure.

The results are in `docs/accompaniment-format.md` (section 6) and in the commit that brought
this folder in. These are clean printed pages; photos do worse.
