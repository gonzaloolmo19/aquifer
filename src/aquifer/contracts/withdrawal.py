"""How to raise cash: what to sell, what to move, and what each option costs."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field

from aquifer.contracts.common import Contract, Isin
from aquifer.notices import NoticeText

__all__ = ["CashSale", "CashTransfer", "Strategy", "Withdrawal", "WithdrawalPlan"]

#: The simple rules the advice is compared with.
Strategy = Literal["lowest_gain", "to_target", "proportional"]


class CashSale(Contract):
    """Units to sell for cash.

    Attributes:
        isin: The asset.
        name: Its name.
        amount: EUR to sell, before fees and tax.
        units: Units at the last known price.
        gain: Gain realised, oldest units first (negative for a loss).
        withheld: Tax the fund's distributor keeps (19 % of the gain); 0 for an ETF.
    """

    isin: Isin
    name: str
    amount: float = Field(gt=0.0)
    units: float
    gain: float
    withheld: float


class CashTransfer(Contract):
    """A tax-free transfer between two funds of the plan."""

    source: Isin
    source_name: str
    target: Isin
    target_name: str
    amount: float = Field(gt=0.0)


class WithdrawalPlan(Contract):
    """One way to raise the cash.

    Attributes:
        before: Transfer to complete **before** selling: it takes the oldest units of a fund
            out of the way, so the sale reaches newer ones with less gain.
        sales: What to sell.
        after: Transfers that bring the funds back to their targets once sold.
        gross: EUR sold.
        fees: Trading costs of the sales (half the spread, commission).
        gain: Net gain realised.
        tax: Extra tax on this year's savings base.
        arrives: EUR that reach the account, after fees and what is withheld.
        set_aside: Of those, EUR to keep for the income tax return (negative: a refund).
        largest_gap: Largest distance of an asset to its target afterwards (weight).
        cost: What it costs in the long run, in EUR of today: the tax and fees, minus the
            later tax they save, plus the price of the drift left behind.
    """

    before: tuple[CashTransfer, ...] = ()
    sales: tuple[CashSale, ...]
    after: tuple[CashTransfer, ...] = ()
    gross: float
    fees: float
    gain: float
    tax: float
    arrives: float
    set_aside: float
    largest_gap: float
    cost: float


class Withdrawal(Contract):
    """Advice to raise ``amount`` EUR, free to spend once every tax is paid.

    Attributes:
        as_of: Date of the calculation.
        amount: EUR wanted after tax and fees.
        years: How long the rest is assumed to stay invested.
        total_value: Portfolio value before selling.
        best: The best way without waiting.
        patient: A better way that needs a transfer to settle first, if there is one worth it.
        alternatives: What simple rules would do, for comparison.
        next_year_saving: Tax saved by leaving part of the sale for January (0 if none, or if it
            is not November yet).
        next_year_share: The part to leave, in [0, 1].
        warnings: Things to know before selling.
    """

    as_of: dt.date
    amount: float
    years: float
    total_value: float
    best: WithdrawalPlan
    patient: WithdrawalPlan | None = None
    alternatives: dict[Strategy, WithdrawalPlan]
    next_year_saving: float = 0.0
    next_year_share: float = 0.0
    warnings: tuple[NoticeText, ...] = ()
