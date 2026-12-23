"""Times that count milliseconds or seconds, in a column of nanoseconds."""

from collections.abc import Sequence

import polars as pl

from tickcheck.model import KINDS
from tickcheck.synth.base import Absent, Injector, Marks, Tools, change, rows_at, run_from
from tickcheck.synth.clean import LEVELS


class WrongUnit(Injector):
    """One row lands on 1 January 1970, when the exchange was closed."""

    name = "timestamp_resolution"
    kinds = frozenset(KINDS)
    reach = 2

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        # In a book only the lowest bid, so that the rest of the snapshot stays as it is.
        behind = LEVELS - 1 if tools.kind == "book_l2" else 0
        uids = [run_from(data, place, LEVELS)[behind] for place in places]
        rows = rows_at(data, uids).select("symbol", pl.col("ts").to_physical())
        too_large = [10**9 if at % 2 else 10**6 for at in range(len(uids))]
        times = [ts // size for ts, size in zip(rows["ts"], too_large, strict=True)]
        # The time also steps back, and what depends on it goes wrong as well.
        marks: dict[str, Sequence[int | Absent]] = {self.name: uids, "monotonic_timestamps": uids}
        if tools.kind == "trades":
            marks["out_of_session"] = uids
        elif tools.kind == "quotes":  # The next quote seems to come 56 years later.
            marks["stale_quotes"] = [run_from(data, uid, 2)[1] for uid in uids]
        elif tools.kind == "bars":
            marks["missing_bars"] = [Absent(symbol, ts) for symbol, ts in rows.rows()]
        return change(data, uids, ts=times), marks


INJECTORS = (WrongUnit(),)
