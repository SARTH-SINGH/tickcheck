"""Trades at a price that nobody else traded at."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change, rows_at, run_from
from tickcheck.synth.clean import TICK


class FarPrint(Injector):
    """5 to 20 % away for one trade or for two in a row, or with the decimal point moved."""

    name = "outlier_prints"
    kinds = frozenset({"trades"})
    reach = 2

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        moves = tools.rng.uniform(0.05, 0.2, len(places)) * tools.rng.choice([-1, 1], len(places))
        uids: list[int] = []
        factors: list[float] = []
        for at, place in enumerate(places):
            run = run_from(data, place, 2 if at % 4 == 1 else 1)
            uids += run
            factors += [10.0 if at % 4 == 3 else 1 + moves[at]] * len(run)
        prices = [
            round(price * factor * TICK) / TICK
            for price, factor in zip(rows_at(data, uids)["price"], factors, strict=True)
        ]
        return change(data, uids, price=prices), {self.name: uids}


INJECTORS = (FarPrint(),)
