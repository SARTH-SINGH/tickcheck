"""A bid above the ask, in quotes and in order books."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at, run_from
from tickcheck.synth.clean import LEVELS, TICK


class Crossed(Injector):
    """One side moves past the other by one to three ticks: the bid at half the places, the ask
    at the others."""

    name = "crossed_book"
    kinds = frozenset({"quotes", "book_l2"})

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        half = len(places) // 2
        up = tools.rng.integers(1, 4, len(places)).tolist()
        down = [-ticks for ticks in up]
        if tools.kind == "quotes":
            rows = rows_at(data, places)
            bids, asks = rows["bid"], rows["ask"]
            data = change(data, places[:half], bid=_ticks_from(asks[:half], up[:half]))
            data = change(data, places[half:], ask=_ticks_from(bids[half:], down[half:]))
            return data, {self.name: places}
        # A snapshot starts with its best bid, and its best ask follows the bids.
        best_asks = [run_from(data, place, LEVELS + 1)[-1] for place in places]
        bids, asks = rows_at(data, places)["price"], rows_at(data, best_asks)["price"]
        data = change(data, places[:half], price=_ticks_from(asks[:half], up[:half]))
        data = change(data, best_asks[half:], price=_ticks_from(bids[half:], down[half:]))
        return data, {self.name: places}


def _ticks_from(prices: pl.Series, ticks: Sequence[int]) -> list[float]:
    return [(round(price * TICK) + tick) / TICK for price, tick in zip(prices, ticks, strict=True)]


INJECTORS = (Crossed(),)
