"""The guided recording flow: "I've executed these orders".

After the orders of a recommendation, the bot can ask for the real figures one
order at a time, instead of the user typing ``/buy world 5.83 350`` for each.
The same holds when a fund transfer arrives. Each step only needs numbers:

* a purchase: ``UNITS EUR``, or just ``UNITS`` if the amount paid was the one
  advised;
* a transfer out: ``UNITS EUR`` redeemed from the source fund, or just ``UNITS``;
* a transfer in: ``UNITS`` received by the destination fund.

A date (``YYYY-MM-DD`` or ``DD/MM/YYYY``) may follow; by default, today.

Nothing here talks to Telegram or writes files. The steps become ordinary
:class:`~aquifer.contracts.ledger.Operation` objects, checked by
:func:`~aquifer.bookkeeping.preview` and written together after a final
confirmation.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from aquifer.bookkeeping import make_operation
from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.recommendation import OrderAdvice
from aquifer.holdings import PendingTransfer

__all__ = [
    "AnswerError",
    "Step",
    "looks_like_date",
    "parse_amount",
    "parse_answer",
    "parse_date",
    "parse_number",
    "steps_for_arrivals",
    "steps_for_orders",
]

StepKind = Literal["buy", "transfer_out", "transfer_in"]


@dataclass(frozen=True, slots=True)
class Step:
    """One question of the flow.

    Attributes:
        kind: The operation it records.
        target: ISIN bought, or receiving the transfer.
        source: ISIN redeemed, for transfers.
        amount: EUR advised (or in transit, for an arrival).
        units: Units expected, when known.
    """

    kind: StepKind
    target: str
    source: str | None
    amount: float
    units: float | None = None


class AnswerError(ValueError):
    """The answer cannot be read; ``key`` names the message that explains how to answer."""

    def __init__(self, key: str, text: str = "") -> None:
        super().__init__(key)
        self.key = key
        self.text = text


def steps_for_orders(orders: Sequence[OrderAdvice]) -> list[Step]:
    """One step per advised order: transfers first, as the engine lists them."""
    steps = []
    for o in orders:
        if o.kind == "transfer":
            assert o.source is not None
            steps.append(Step("transfer_out", o.target, o.source, o.amount))
        else:
            steps.append(Step("buy", o.target, None, o.amount, o.units_estimate))
    return steps


def steps_for_arrivals(pending: Sequence[PendingTransfer]) -> list[Step]:
    """One step per fund transfer in transit, oldest first."""
    return [Step("transfer_in", p.target, p.source, p.amount)
            for p in sorted(pending, key=lambda p: p.date)]


def parse_number(text: str) -> float:
    """A positive number, with a dot or a comma for decimals.

    With both, the last one is the decimal mark (``1.040,50`` and ``1,040.50``).

    Raises:
        ValueError: Not a positive finite number.
    """
    raw = text.strip()
    if "," in raw and "." in raw:
        decimal = "," if raw.rfind(",") > raw.rfind(".") else "."
        raw = raw.replace("." if decimal == "," else ",", "").replace(",", ".")
    else:
        raw = raw.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", raw) or not float(raw) > 0.0:
        raise ValueError(text)
    return float(raw)


def parse_amount(text: str) -> float:
    """An amount of EUR: like :func:`parse_number`, but ``1.040`` is one thousand and forty.

    An amount has two decimals at most, so groups of three digits are thousands, with
    either mark. Units often have three decimals or more, and are read as such.

    Raises:
        ValueError: Not a positive finite number.
    """
    raw = text.strip()
    if re.fullmatch(r"[1-9]\d{0,2}(\.\d{3})+|[1-9]\d{0,2}(,\d{3})+", raw):
        raw = raw.replace(".", "").replace(",", "")
    return parse_number(raw)


def parse_date(text: str) -> dt.date:
    """``YYYY-MM-DD`` or ``DD/MM/YYYY``.

    Raises:
        ValueError: Neither, or not a real day.
    """
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", text):
        day, month, year = (int(x) for x in text.split("/"))
        return dt.date(year, month, day)
    return dt.date.fromisoformat(text)


def looks_like_date(text: str) -> bool:
    """Shaped like a date (it may still be an impossible one)."""
    return bool(re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}", text))


def parse_answer(plan: Plan, step: Step, text: str, today: dt.date) -> Operation:
    """The operation described by the answer to ``step``.

    Raises:
        AnswerError: The answer is not one or two positive numbers and an optional date.
        OperationError: The figures make an invalid operation.
    """
    words = text.replace(";", " ").split()
    date = today
    if words and looks_like_date(words[-1]):
        try:
            date = parse_date(words[-1])
        except ValueError:
            raise AnswerError("bad_date", words[-1]) from None
        words.pop()
    expected = 1 if step.kind == "transfer_in" else 2
    if not 1 <= len(words) <= expected:
        raise AnswerError(f"answer_{step.kind}")
    numbers = []
    for word, parse in zip(words, (parse_number, parse_amount)):  # units, then EUR
        try:
            numbers.append(parse(word))
        except ValueError:
            raise AnswerError("bad_number", word) from None
    units = numbers[0]
    if step.kind == "transfer_in":
        assert step.source is not None
        return make_operation(plan, "transfer_in", step.target, units, None, date,
                              counterparty=step.source)
    amount = numbers[1] if len(numbers) == 2 else round(step.amount, 2)
    if step.kind == "transfer_out":
        assert step.source is not None
        return make_operation(plan, "transfer_out", step.source, units, amount, date,
                              counterparty=step.target)
    return make_operation(plan, "buy", step.target, units, amount, date)
