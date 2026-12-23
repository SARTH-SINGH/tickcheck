"""A feed that stops for a while and then goes on."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, remove, rows_at, run_from


class Silence(Injector):
    """Enough quotes in a row are gone that more than a minute of open market has none."""

    name = "stale_quotes"
    kinds = frozenset({"quotes"})
    reach = 360

    def inject(
        self,
        data: pl.DataFrame,
        places: Sequence[int],
        tools: Tools,  # noqa: ARG002
    ) -> tuple[pl.DataFrame, Marks]:
        gone: list[int] = []
        next_quotes, after_gaps = [], []
        for place in places:
            # Quotes are half a second apart on average, so 300 of them are never under a minute.
            run = run_from(data, place, self.reach)
            gone += run[1:301]
            left = rows_at(data, run[301:])
            next_quotes.append(left["uid"][0])
            # The numbers of the lost quotes are missing too, in both channels.
            after_gaps += left.unique("channel", keep="first", maintain_order=True)["uid"].to_list()
        marks = {self.name: next_quotes, "sequence_gaps": after_gaps}
        return remove(data, gone), marks


INJECTORS = (Silence(),)
