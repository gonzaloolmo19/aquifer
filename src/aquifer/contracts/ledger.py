"""The operations log: every buy, sell and fund transfer, appended as it happens.

Holdings, lots, cost basis and money in transit are derived from it
(:mod:`aquifer.holdings`), never typed in separately.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field, field_validator, model_validator

from aquifer.contracts.common import Contract, Isin

__all__ = ["Operation", "OperationKind"]

OperationKind = Literal["buy", "sell", "transfer_out", "transfer_in"]


class Operation(Contract):
    """One executed operation, in EUR.

    A Spanish fund transfer is two rows, because the money is out of the
    market in between: ``transfer_out`` when the source fund is redeemed and
    ``transfer_in`` when the destination fund is bought. Until the second row
    exists, the amount counts as in transit.

    Attributes:
        date: Date the operation was valued (trade date or NAV date).
        kind: ``buy``, ``sell``, ``transfer_out`` or ``transfer_in``.
        isin: The asset bought, sold, redeemed (``transfer_out``) or
            subscribed (``transfer_in``).
        units: Units bought, sold, redeemed or received (> 0).
        amount: EUR. For ``buy``, the total paid including fees, which is the
            acquisition cost. For ``sell``, the net amount received. For
            ``transfer_out``, the redemption value. Optional for
            ``transfer_in``, where the cost is inherited.
        counterparty: For ``transfer_out``, the destination fund. For
            ``transfer_in``, the source fund. Empty otherwise.
        note: Free text, kept on one line (line breaks become spaces).
    """

    date: dt.date
    kind: OperationKind
    isin: Isin
    units: float = Field(gt=0.0)
    amount: float | None = Field(default=None, gt=0.0)
    counterparty: Isin | None = None
    note: str = ""

    @field_validator("note")
    @classmethod
    def _one_line(cls, value: str) -> str:
        # The log is edited by hand and by line: a row must never span two of them.
        return " ".join(value.split())

    @model_validator(mode="after")
    def _fields_match_kind(self) -> Operation:
        transfer = self.kind in ("transfer_out", "transfer_in")
        if self.kind != "transfer_in" and self.amount is None:
            raise ValueError(f"a {self.kind} needs an amount")
        if transfer and self.counterparty is None:
            raise ValueError(f"a {self.kind} needs a counterparty (the other fund)")
        if not transfer and self.counterparty is not None:
            raise ValueError(f"a {self.kind} has no counterparty")
        if self.counterparty == self.isin:
            raise ValueError("a transfer needs two different funds")
        return self
