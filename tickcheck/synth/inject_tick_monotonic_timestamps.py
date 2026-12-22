"""Rows that arrive with the time of the one before them, in every kind of data."""

from collections.abc import Sequence

import polars as pl

from tickcheck.model import KINDS
from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at, run_from
from tickcheck.synth.clean import LEVELS


class SwappedTimes(Injector):
    """Two neighbours swap their times, so the later one steps back and all else stays true."""

    name = "monotonic_timestamps"
    kinds = frozenset(KINDS)
    reach = 2

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        size = 2 * LEVELS if tools.kind == "book_l2" else 1
        pairs = [run_from(data, place, 2 * size) for place in places]
        uids = [uid for pair in pairs for uid in pair]
        swapped = [uid for pair in pairs for uid in pair[size:] + pair[:size]]
        data = change(data, uids, ts=rows_at(data, swapped)["ts"].to_list())
        return data, {self.name: [pair[size] for pair in pairs]}


INJECTORS = (SwappedTimes(),)
