r"""Holdings derived from the operations log: lots, cost basis and money in transit.

Rules (Spanish personal income tax, LIRPF):

* **FIFO.** Sales and transfers take the oldest units first (art. 37.2).
* **Fund transfers** (art. 94.1.a). The destination units keep the acquisition
  date and cost of the units redeemed. Each lot taken from the source becomes a
  lot of the destination with the same date and cost. The units received are
  split among them in proportion to the units they came from.
* **Acquisition cost** is the amount paid including fees. A sale's gain is its
  net proceeds minus the cost of the lots it consumed.
* **Splits** multiply the units of every open lot. Cost and dates stay.

Operations are replayed in date order. Ties keep the order of the log.
Pure functions, no I/O.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

from aquifer.contracts.ledger import Operation
from aquifer.notices import notice

__all__ = ["Disposal", "Holdings", "LedgerError", "Lot", "PendingTransfer", "Split", "replay"]

#: Relative tolerance on unit counts (fractional units carry rounding noise).
UNIT_TOL: Final = 1e-9


@dataclass(frozen=True, slots=True)
class Lot:
    """Units of one asset acquired on one date, with their acquisition cost (EUR)."""

    isin: str
    acquired: dt.date
    units: float
    cost: float

    def part(self, units: float) -> Lot:
        """The same lot with ``units`` units and the matching share of the cost."""
        return Lot(self.isin, self.acquired, units, self.cost * units / self.units)


@dataclass(frozen=True, slots=True)
class Disposal:
    """The part of a sale that consumed one lot: a realised gain or loss."""

    date: dt.date
    isin: str
    acquired: dt.date
    units: float
    proceeds: float
    cost: float

    @property
    def gain(self) -> float:
        return self.proceeds - self.cost


@dataclass(frozen=True, slots=True)
class PendingTransfer:
    """A fund transfer redeemed at the source and not yet received at the destination."""

    date: dt.date
    source: str
    target: str
    units: float
    amount: float
    lots: tuple[Lot, ...]


@dataclass(frozen=True, slots=True)
class Split:
    """``ratio`` new units of ``isin`` for each old one, from ``date`` on."""

    date: dt.date
    isin: str
    ratio: float


@dataclass(frozen=True, slots=True)
class Holdings:
    """State after replaying the log.

    Attributes:
        as_of: Date of the last operation replayed (``None`` for an empty log).
        lots: Open lots, grouped by asset in order of first appearance, oldest
            first within each asset.
        pending: Transfers out whose transfer in has not been recorded.
        disposals: Every realised gain or loss, in date order.
        splits: Every split, in date order; a price from before one is per old unit.
    """

    as_of: dt.date | None
    lots: tuple[Lot, ...]
    pending: tuple[PendingTransfer, ...]
    disposals: tuple[Disposal, ...]
    splits: tuple[Split, ...] = ()

    @property
    def isins(self) -> tuple[str, ...]:
        """Assets with open lots, in order of first appearance."""
        return tuple(dict.fromkeys(lot.isin for lot in self.lots))

    def lots_of(self, isin: str) -> tuple[Lot, ...]:
        return tuple(lot for lot in self.lots if lot.isin == isin)

    def units(self, isin: str) -> float:
        return math.fsum(lot.units for lot in self.lots if lot.isin == isin)

    def cost_basis(self, isin: str) -> float:
        return math.fsum(lot.cost for lot in self.lots if lot.isin == isin)

    def incoming(self, isin: str) -> float:
        """EUR in transit toward ``isin``."""
        return math.fsum(p.amount for p in self.pending if p.target == isin)

    def incoming_cost(self, isin: str) -> float:
        """Acquisition cost of the lots in transit toward ``isin`` (it moves with them)."""
        return math.fsum(lot.cost for p in self.pending if p.target == isin for lot in p.lots)

    def realized_gain(self, year: int) -> float:
        """Net realised gain of a calendar year (losses included)."""
        return math.fsum(d.gain for d in self.disposals if d.date.year == year)


class LedgerError(ValueError):
    """An operation is impossible given the ones before it.

    Attributes:
        index: Position of the operation in the log as given.
        detail: What is wrong.
    """

    def __init__(self, index: int, detail: str) -> None:
        self.index = index
        self.detail = detail
        super().__init__(f"operation {index}: {detail}")


def _insert(book: dict[str, list[Lot]], lot: Lot) -> None:
    lots = book.setdefault(lot.isin, [])
    at = bisect.bisect_right([existing.acquired for existing in lots], lot.acquired)
    lots.insert(at, lot)


def _take(book: dict[str, list[Lot]], op: Operation, index: int) -> list[Lot]:
    """Remove ``op.units`` from the oldest lots of ``op.isin``; return the parts taken."""
    lots = book.get(op.isin, [])
    held = math.fsum(lot.units for lot in lots)
    if op.units > held + UNIT_TOL * max(1.0, held):
        raise LedgerError(
            index, notice("more_than_held", kind=op.kind, units=op.units, isin=op.isin, held=held)
        )
    taken: list[Lot] = []
    remaining = op.units
    while lots and remaining > 0.0:
        lot = lots[0]
        if lot.units <= remaining + UNIT_TOL * max(1.0, lot.units):
            taken.append(lots.pop(0))
            remaining -= lot.units
        else:
            taken.append(lot.part(remaining))
            lots[0] = lot.part(lot.units - remaining)
            remaining = 0.0
    if not lots:
        book.pop(op.isin, None)
    return taken


def replay(operations: Sequence[Operation], as_of: dt.date | None = None) -> Holdings:
    """Replay the log up to ``as_of`` (inclusive; ``None`` = everything).

    Raises:
        LedgerError: A sale or transfer of more units than held, a ``transfer_in``
            with no matching ``transfer_out``, or a split of an asset not held.
    """
    order = sorted(range(len(operations)), key=lambda i: operations[i].date)
    book: dict[str, list[Lot]] = {}
    pending: list[PendingTransfer] = []
    disposals: list[Disposal] = []
    splits: list[Split] = []
    last: dt.date | None = None
    for i in order:
        op = operations[i]
        if as_of is not None and op.date > as_of:
            break
        last = op.date
        if op.kind == "buy":
            assert op.amount is not None  # enforced by Operation
            _insert(book, Lot(op.isin, op.date, op.units, op.amount))
        elif op.kind == "sell":
            assert op.amount is not None
            taken = _take(book, op, i)
            total = math.fsum(lot.units for lot in taken)
            for lot in taken:
                proceeds = op.amount * lot.units / total
                disposals.append(
                    Disposal(op.date, op.isin, lot.acquired, lot.units, proceeds, lot.cost)
                )
        elif op.kind == "transfer_out":
            assert op.amount is not None and op.counterparty is not None
            taken = _take(book, op, i)
            pending.append(
                PendingTransfer(op.date, op.isin, op.counterparty, op.units, op.amount, tuple(taken))
            )
        elif op.kind == "split":
            if op.isin not in book:
                raise LedgerError(i, notice("split_not_held", isin=op.isin, date=op.date))
            book[op.isin] = [replace(lot, units=lot.units * op.units) for lot in book[op.isin]]
            splits.append(Split(op.date, op.isin, op.units))
        else:  # transfer_in
            match = next(
                (p for p in pending if p.source == op.counterparty and p.target == op.isin), None
            )
            if match is None:
                raise LedgerError(
                    i, notice("no_transfer_out", target=op.isin, source=op.counterparty)
                )
            pending.remove(match)
            total = math.fsum(lot.units for lot in match.lots)
            for lot in match.lots:
                _insert(book, Lot(op.isin, lot.acquired, op.units * lot.units / total, lot.cost))
    lots = tuple(lot for isin_lots in book.values() for lot in isin_lots)
    return Holdings(last, lots, tuple(pending), tuple(disposals), tuple(splits))
