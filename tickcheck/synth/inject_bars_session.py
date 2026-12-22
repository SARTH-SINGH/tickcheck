"""Trades with a time at which the market was closed."""

from bisect import bisect_right
from collections.abc import Sequence
from typing import Final

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at, run_from
from tickcheck.synth.clean import MINUTE, trading_hours

_HOUR: Final = 60 * MINUTE


class ClosedMarket(Injector):
    name = "out_of_session"
    kinds = frozenset({"trades"})
    reach = 2
    """The trade, and the next one, which may then be earlier than the one before it."""

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        hours = trading_hours()
        opens = [opened for opened, _ in hours]
        shift = int(tools.rng.integers(4))
        wrong = []
        for at, time in enumerate(rows_at(data, places)["ts"].to_physical(), shift):
            opened, closed = hours[bisect_right(opens, time) - 1]
            # The smallest mistakes, and the usual ones: early and late trading
            choices = (opened - 1, closed, opened - 2 * _HOUR, closed + _HOUR)
            wrong.append(choices[at % len(choices)])
        data = change(data, places, ts=wrong)
        # The order of the rows stays, so some times now go backwards.
        touched = [uid for place in places for uid in run_from(data, place, self.reach)]
        backwards = pl.col("ts") < pl.col("ts").shift(1).over("symbol")
        found = data.filter(backwards & pl.col("uid").is_in(touched))["uid"].to_list()
        return data, {self.name: places, "monotonic_timestamps": found}


INJECTORS = (ClosedMarket(),)
