"""Slices that read a stored array a bounded number of values at a time."""

from __future__ import annotations

import math
from collections.abc import Iterator

# 128 MiB of 64-bit values per read.
PIECE_VALUES = 1 << 24


def piece_slices(shape: tuple[int, ...]) -> Iterator[slice]:
    """Yield slices of the first axis that together cover it, each of at most ``PIECE_VALUES`` values.

    A single row that holds more than ``PIECE_VALUES`` values is yielded whole.
    """
    rows = max(1, PIECE_VALUES // max(1, math.prod(shape[1:])))
    for start in range(0, shape[0], rows):
        yield slice(start, min(start + rows, shape[0]))
