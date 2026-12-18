"""What of the status line fits next to the antenna direction.

Without Qt, so that the choice can be checked without a window.
"""
from __future__ import annotations

import re
from collections.abc import Callable

SEPARATOR = "   |   "


def fit(parts: list[tuple[int, str]], width: float,
        measure: Callable[[str], float]) -> str:
    """Join the parts; leave out the least important until they fit.

    ``parts`` are ``(rank, text)`` in display order, rank 0 is the most
    important.  Rank 0 is never left out: a warning that disappears because
    the window is small would be worse than one that is cut off.
    """
    kept = list(parts)
    while True:
        text = SEPARATOR.join(t for _, t in kept)
        worst = max((rank for rank, _ in kept), default=0)
        # Measured with every digit, and the space padding it, as a zero:
        # otherwise a value going from 9 to 10 makes its neighbor flicker.
        if worst == 0 or measure(re.sub(r"\d| (?= *[\d.])", "0", text)) <= width:
            return text
        kept = [p for p in kept if p[0] != worst]
