"""Prices and sizes that are zero or negative, in every kind of data."""

from collections.abc import Sequence

import polars as pl

from tickcheck.model import KINDS
from tickcheck.synth.base import Injector, Marks, Tools, change, run_from
from tickcheck.synth.clean import LEVELS


class Nonpositive(Injector):
    name = "nonpositive_values"
    kinds = frozenset(KINDS)

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        if tools.kind == "book_l2":
            return self._in_books(data, places)
        if tools.kind == "bars":
            # Zero and negative lows. The other prices stay above them, so the bar still holds.
            lows = [0.0 if at % 2 else -1.0 for at in range(len(places))]
            return change(data, places, low=lows), {self.name: places}
        first, second = ("price", "size") if tools.kind == "trades" else ("bid", "ask_size")
        half = len(places) // 2
        prices, sizes = places[:half], places[half:]
        data = change(data, prices, **{first: [0.0 if at % 2 else -1.0 for at in range(half)]})
        data = change(
            data, sizes, **{second: [0.0 if at % 2 else -5.0 for at in range(len(sizes))]}
        )
        marks = {self.name: places}
        if tools.kind == "trades":  # A price of 0 is also far away from the others.
            marks["outlier_prints"] = prices
        return data, marks

    def _in_books(self, data: pl.DataFrame, places: Sequence[int]) -> tuple[pl.DataFrame, Marks]:
        """The lowest bid of a snapshot, so that the best prices stay as they are."""
        lowest = [run_from(data, place, LEVELS)[-1] for place in places]
        half = len(places) // 2
        data = change(data, lowest[:half], price=[-1.0] * half)
        sizes = [-5.0] * (len(places) - half)
        return change(data, lowest[half:], size=sizes), {self.name: lowest}


INJECTORS = (Nonpositive(),)
