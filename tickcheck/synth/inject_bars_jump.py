"""Stretches of bars at another price level, as if a split was applied to a part of the data."""

from collections.abc import Sequence
from typing import Final

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at, run_from

_FACTORS: Final = (1 / 2, 10.0, 2 / 3, 4 / 5, 1 / 20, 1.3)
_PRICES: Final = ("open", "high", "low", "close")


class PriceJumps(Injector):
    name = "price_jump"
    kinds = frozenset({"bars"})
    reach = 11
    """Ten bars at the other level, and the one after them, where the price jumps back."""

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        jumps = []
        factors = tools.rng.permutation(_FACTORS).tolist()
        for at, place in enumerate(places):
            *moved, after = run_from(data, place, self.reach)
            rows = rows_at(data, moved)
            factor = factors[at % len(factors)]
            prices = {name: (rows[name] * factor).to_list() for name in _PRICES}
            data = change(data, moved, **prices)
            jumps += [place, after]
        return data, {self.name: jumps}


INJECTORS = (PriceJumps(),)
