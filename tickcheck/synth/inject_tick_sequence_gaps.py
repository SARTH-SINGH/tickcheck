"""Messages that got lost, so that a number is missing in the sequence."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, remove, rows_at, run_from


class LostMessages(Injector):
    """One message or three in a row are gone from the channel of the place."""

    name = "sequence_gaps"
    kinds = frozenset({"trades", "quotes", "book_l2"})
    # Enough rows of both channels, or a few whole snapshots, that the next message is among them.
    reach = 60

    def inject(
        self,
        data: pl.DataFrame,
        places: Sequence[int],
        tools: Tools,  # noqa: ARG002
    ) -> tuple[pl.DataFrame, Marks]:
        gone: list[int] = []
        marked = []
        for at, place in enumerate(places):
            rows = rows_at(data, run_from(data, place, self.reach))
            same = rows.filter(pl.col("channel") == rows["channel"][0])
            messages = same.group_by("seq", maintain_order=True).agg("uid")["uid"].to_list()
            lost = 3 if at % 2 else 1
            gone += [uid for message in messages[1 : 1 + lost] for uid in message]
            marked.append(messages[1 + lost][0])
        return remove(data, gone), {self.name: marked}


INJECTORS = (LostMessages(),)
