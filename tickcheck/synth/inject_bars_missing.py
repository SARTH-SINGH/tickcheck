"""Bars that were lost, one or several in a row."""

from collections.abc import Sequence
from typing import Final

import polars as pl

from tickcheck.synth.base import Absent, Injector, Marks, Tools, remove, rows_at, run_from

_LENGTHS: Final = (1, 1, 2, 5, 10, 30)


class LostBars(Injector):
    name = "missing_bars"
    kinds = frozenset({"bars"})
    reach = max(_LENGTHS)

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        """A hole is one error, at the time of its first bar."""
        lengths = tools.rng.permutation(_LENGTHS).tolist()
        first = rows_at(data, places).select("symbol", pl.col("ts").to_physical())
        gone: list[int] = []
        for at, place in enumerate(places):
            gone += run_from(data, place, lengths[at % len(lengths)])
        return remove(data, gone), {self.name: [Absent(*row) for row in first.rows()]}


INJECTORS = (LostBars(),)
