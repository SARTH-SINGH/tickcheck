"""Bars whose own numbers contradict each other."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at


class BrokenBars(Injector):
    name = "ohlc_consistency"
    kinds = frozenset({"bars"})

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        """The open and the close stay, so nothing else is wrong with these bars."""
        rows = rows_at(data, places)
        top = rows.select(pl.max_horizontal("open", "close")).to_series().to_list()
        bottom = rows.select(pl.min_horizontal("open", "close")).to_series().to_list()
        high, low, volume = (rows[name].to_list() for name in ("high", "low", "volume"))
        for at, off in enumerate(tools.rng.integers(1, 50, len(places)) / 100):
            way = at % 5
            if way == 0:
                high[at] = top[at] - off
            elif way == 1:
                low[at] = bottom[at] + off
            elif way == 2:
                high[at], low[at] = bottom[at] - off, top[at] + off
            elif way == 3:
                volume[at] = -volume[at]
            else:
                high[at], volume[at] = top[at] - off, -1.0
        return change(data, places, high=high, low=low, volume=volume), {self.name: places}


INJECTORS = (BrokenBars(),)
