"""Run the recognition engine with the staves of a page tied together in pairs.

The engine decides which staves belong to one system by looking for the lines
and braces that join them, and on some photos it joins three. For a page known
to be printed in pairs (see regroup.py) this starts the engine with that one
decision replaced: staves are paired from the top of the page down.

Usage: python engine.py <image> [engine options]
"""
import sys

import homr.main as engine
from homr.model import MultiStaff


def _in_pairs(debug, staffs, brace_dot):
    ordered = sorted(staffs, key=lambda staff: staff.min_y)
    if len(ordered) < 2 or len(ordered) % 2:
        return _as_found(debug, staffs, brace_dot)
    return [MultiStaff([upper.merge(lower)], []) for upper, lower in zip(ordered[0::2], ordered[1::2])]


_as_found = engine.find_braces_brackets_and_grand_staff_lines
engine.find_braces_brackets_and_grand_staff_lines = _in_pairs

if __name__ == "__main__":
    engine.main()
