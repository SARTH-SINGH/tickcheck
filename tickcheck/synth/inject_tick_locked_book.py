"""A bid equal to the ask, in quotes and in order books."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at, run_from
from tickcheck.synth.clean import LEVELS


class Locked(Injector):
    """The bid takes the price of the ask."""

    name = "locked_book"
    kinds = frozenset({"quotes", "book_l2"})

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        if tools.kind == "quotes":
            asks = rows_at(data, places)["ask"].to_list()
            return change(data, places, bid=asks), {self.name: places}
        # A snapshot starts with its best bid, and its best ask follows the bids.
        best_asks = [run_from(data, place, LEVELS + 1)[-1] for place in places]
        asks = rows_at(data, best_asks)["price"].to_list()
        return change(data, places, price=asks), {self.name: places}


INJECTORS = (Locked(),)
