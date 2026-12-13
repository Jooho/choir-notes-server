"""How much of the piano does the server find? Pages whose true notes are known are compared
with what the server answers for them, measure by measure.

Usage (after render.py, topng.mjs and reading every page, see README.md):

    python3 compare.py <folder with the read pages>

For every page <piece>-<n> the folder holds what reader.py wrote: <piece>-<n>.musicxml,
.layout.json and .piano.musicxml. pages/info.json and pages/*.svg (from render.py) say which
piece a page belongs to and how many measures it holds.
"""
import collections
import json
import os
import re
import sys
import warnings

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
warnings.filterwarnings("ignore")

from music21 import converter  # noqa: E402

from app.convert import musicxml_to_song  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def true_notes(part):
    """[(measure counted from 0, place in the measure in quarters, key)] for every note that is struck
    (not the later halves of tied notes, no grace notes)."""
    found = []
    for index, measure in enumerate(part.getElementsByClass("Measure")):
        for note in measure.recurse().notes:
            if note.duration.isGrace or (note.tie is not None and note.tie.type in ("stop", "continue")):
                continue
            at = round(float(note.getOffsetInHierarchy(measure)) * 12) / 12
            found.extend((index, at, pitch.midi) for pitch in note.pitches)
    return found


def top_and_bottom(notes):
    """What would be left if only the highest and the lowest note of each hand were kept at every moment."""
    moments = collections.defaultdict(list)
    for hand, measure, at, midi in notes:
        moments[(hand, measure, at)].append(midi)
    return [(measure, at, midi) for (_, measure, at), keys in moments.items() for midi in {max(keys), min(keys)}]


def score(truth, read):
    true, got = set(truth), set(read)
    hit = len(true & got)
    return hit, len(true), len(got)


def main(folder):
    info = json.load(open(os.path.join(HERE, "pages", "info.json")))
    sums = collections.Counter()
    for name, meta in info.items():
        source = converter.parse(meta["source"])
        truth_all = [note for part in source.parts if "piano" in (part.partName or "").lower() for note in true_notes(part)]
        counts = [open(os.path.join(HERE, "pages", f"{name}-{n}.svg")).read().count('class="measure')
                  for n in range(1, meta["pages"] + 1)]
        read, covered, first = [], set(), 0
        for n, count in enumerate(counts, start=1):
            base = os.path.join(folder, f"{name}-{n}")
            if os.path.exists(base + ".musicxml") and os.path.exists(base + ".layout.json"):
                layout = json.load(open(base + ".layout.json"))
                piano = base + ".piano.musicxml"
                song = musicxml_to_song(base + ".musicxml", layout if layout.get("kind") == "choir" else None, None,
                                        piano if os.path.exists(piano) else None)
                for note in (song.get("accompaniment") or {}).get("notes", []):
                    if note["tie"] in ("stop", "continue") or note["measure"] > count:
                        continue
                    read.append((note["hand"], first + note["measure"] - 1, round((note["beat"] - 1) * 12) / 12, note["midi"]))
                covered.update(range(first, first + count))
            first += count
        truth = [note for note in truth_all if note[0] in covered]
        everything = score(truth, [note[1:] for note in read])
        thin = score(truth, top_and_bottom(read))
        print(f"{name:11s} all chord notes: found {everything[0] / max(1, everything[1]):6.1%} of {everything[1]} true notes, "
              f"{everything[0] / max(1, everything[2]):6.1%} of {everything[2]} read notes are true | "
              f"top and bottom only: found {thin[0] / max(1, thin[1]):6.1%}")
        sums.update(hit=everything[0], true=everything[1], read=everything[2], thin=thin[0])
    if sums["true"]:
        print(f"{'together':11s} all chord notes: found {sums['hit'] / sums['true']:6.1%} of {sums['true']} true notes, "
              f"{sums['hit'] / max(1, sums['read']):6.1%} of {sums['read']} read notes are true | "
              f"top and bottom only: found {sums['thin'] / sums['true']:6.1%}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "read"))
