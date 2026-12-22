"""Rows that were sent twice, in every kind of data."""

from collections.abc import Sequence

import polars as pl

from tickcheck.model import KINDS
from tickcheck.synth.base import Injector, Marks, Tools, insert_after, rows_at


class SentTwice(Injector):
    """An exact copy directly after the row, as when a message is delivered again."""

    name = "duplicate_rows"
    kinds = frozenset(KINDS)

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        uids = tools.new_uids(len(places))
        copies = rows_at(data, places).with_columns(uid=pl.Series(uids, dtype=pl.Int64))
        return insert_after(data, places, copies), {self.name: uids}


INJECTORS = (SentTwice(),)
