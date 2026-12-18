"""Operations log → lots: FIFO, transfers that inherit cost and date, money in transit."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import numpy as np
import pytest

from aquifer.contracts import Operation
from aquifer.holdings import LedgerError, replay
from aquifer.tax import estimate_sale, incremental_tax, savings_tax

A, B, ETF = "ZZ0000000016", "ZZ0000000024", "ZZ0000000040"
D = dt.date


def op(date: str, kind: str, isin: str, units: float, amount: float | None = None,
       counterparty: str | None = None) -> Operation:
    data: dict[str, Any] = {"date": date, "kind": kind, "isin": isin, "units": units}
    if amount is not None:
        data["amount"] = amount
    if counterparty is not None:
        data["counterparty"] = counterparty
    return Operation.model_validate(data)


def test_buys_make_lots_in_date_order() -> None:
    h = replay([op("2025-02-01", "buy", A, 2, 300), op("2025-01-01", "buy", A, 1, 100)])
    assert [lot.acquired for lot in h.lots] == [D(2025, 1, 1), D(2025, 2, 1)]
    assert h.units(A) == 3 and h.cost_basis(A) == 400 and h.as_of == D(2025, 2, 1)


def test_sale_consumes_oldest_lots_first() -> None:
    h = replay([
        op("2024-01-01", "buy", ETF, 10, 1000),  # 100 per unit
        op("2025-01-01", "buy", ETF, 10, 1500),  # 150 per unit
        op("2026-01-01", "sell", ETF, 15, 3000),  # 200 per unit
    ])
    (left,) = h.lots
    assert (left.acquired, left.units, left.cost) == (D(2025, 1, 1), 5, 750)
    first, second = h.disposals
    assert (first.acquired, first.units, first.cost, first.proceeds) == (D(2024, 1, 1), 10, 1000, 2000)
    assert (second.units, second.cost, second.proceeds) == (5, 750, 1000)
    assert h.realized_gain(2026) == pytest.approx(1250)
    assert h.realized_gain(2025) == 0


def test_selling_everything_closes_the_position() -> None:
    h = replay([op("2024-01-01", "buy", ETF, 1 / 3, 10), op("2024-02-01", "sell", ETF, 0.333333333333, 12)])
    assert h.lots == () and h.isins == ()


def test_overselling_is_an_error_with_its_position() -> None:
    ops = [op("2024-01-01", "buy", ETF, 1, 10), op("2024-02-01", "sell", ETF, 2, 20)]
    with pytest.raises(LedgerError) as err:
        replay(ops)
    assert err.value.index == 1 and "only 1" in err.value.detail


def test_transfer_inherits_dates_and_costs() -> None:
    """Art. 94.1.a: the destination keeps the acquisition value and date of what left."""
    h = replay([
        op("2023-01-01", "buy", A, 10, 1000),
        op("2024-01-01", "buy", A, 10, 2000),
        op("2025-01-01", "buy", B, 5, 50),
        op("2026-01-10", "transfer_out", A, 15, 3600, B),  # 240 per unit of A
        op("2026-01-13", "transfer_in", B, 360, counterparty=A),  # 10 per unit of B
    ])
    assert h.pending == () and h.disposals == ()
    lots_b = h.lots_of(B)
    assert [lot.acquired for lot in lots_b] == [D(2023, 1, 1), D(2024, 1, 1), D(2025, 1, 1)]
    assert [lot.units for lot in lots_b] == pytest.approx([240, 120, 5])
    assert [lot.cost for lot in lots_b] == pytest.approx([1000, 1000, 50])
    assert h.units(A) == 5 and h.cost_basis(A) == pytest.approx(1000)
    assert h.cost_basis(A) + h.cost_basis(B) == pytest.approx(3050)  # basis is conserved


def test_pending_transfer_is_money_in_transit() -> None:
    h = replay([op("2026-01-01", "buy", A, 10, 1000), op("2026-01-10", "transfer_out", A, 4, 480, B)])
    (p,) = h.pending
    assert (p.source, p.target, p.amount) == (A, B, 480)
    assert h.incoming(B) == 480 and h.incoming(A) == 0
    assert h.units(A) == 6 and h.units(B) == 0


def test_transfer_in_without_transfer_out_is_an_error() -> None:
    with pytest.raises(LedgerError, match="no earlier transfer_out"):
        replay([op("2026-01-01", "buy", A, 10, 1000), op("2026-01-02", "transfer_in", B, 3, counterparty=A)])


def test_transfer_in_matches_the_oldest_pending() -> None:
    h = replay([
        op("2026-01-01", "buy", A, 10, 1000),
        op("2026-01-02", "transfer_out", A, 1, 100, B),
        op("2026-01-03", "transfer_out", A, 2, 200, B),
        op("2026-01-06", "transfer_in", B, 10, counterparty=A),
    ])
    (p,) = h.pending
    assert p.units == 2


def test_as_of_ignores_later_operations() -> None:
    ops = [op("2026-01-01", "buy", A, 10, 1000), op("2026-02-01", "sell", A, 10, 1100)]
    assert replay(ops, D(2026, 1, 31)).units(A) == 10
    assert replay(ops).units(A) == 0


@pytest.mark.parametrize("seed", range(20))
def test_random_logs_conserve_units_and_basis(seed: int) -> None:
    rng = np.random.default_rng(seed)
    ops: list[Operation] = []
    held = {A: 0.0, B: 0.0}
    bought = 0.0
    day = D(2020, 1, 1)
    for _ in range(40):
        day += dt.timedelta(days=int(rng.integers(1, 30)))
        isin = A if rng.random() < 0.5 else B
        other = B if isin == A else A
        if held[isin] < 1.0 or rng.random() < 0.5:
            units = float(rng.uniform(1, 10))
            amount = float(units * rng.uniform(5, 15))
            ops.append(op(day.isoformat(), "buy", isin, units, amount))
            held[isin] += units
            bought += amount
        else:
            units = float(held[isin] * rng.uniform(0.1, 1.0))
            ops.append(op(day.isoformat(), "transfer_out", isin, units, 100.0, other))
            received = float(units * rng.uniform(0.5, 2.0))
            ops.append(op(day.isoformat(), "transfer_in", other, received, counterparty=isin))
            held[isin] -= units
            held[other] += received
    h = replay(ops)
    assert h.units(A) == pytest.approx(held[A], abs=1e-9)
    assert h.units(B) == pytest.approx(held[B], abs=1e-9)
    assert h.cost_basis(A) + h.cost_basis(B) == pytest.approx(bought, rel=1e-12)
    assert all(lot.units > 0 for lot in h.lots)


# ---------------------------------------------------------------------- tax


@pytest.mark.parametrize(
    ("base", "tax"),
    [(0, 0), (-5, 0), (6_000, 1_140), (10_000, 1_140 + 840), (50_000, 1_140 + 9_240),
     (300_000, 1_140 + 9_240 + 34_500 + 27_000), (400_000, 1_140 + 9_240 + 34_500 + 27_000 + 30_000)],
)
def test_savings_scale(base: float, tax: float) -> None:
    assert savings_tax(base) == pytest.approx(tax)


def test_incremental_tax_uses_the_marginal_bracket() -> None:
    assert incremental_tax(1_000) == pytest.approx(190)
    assert incremental_tax(1_000, prior_base=5_500) == pytest.approx(500 * 0.19 + 500 * 0.21)
    assert incremental_tax(-1_000, prior_base=500) == pytest.approx(-95)  # only down to zero


def test_estimate_sale_follows_fifo() -> None:
    h = replay([op("2024-01-01", "buy", ETF, 10, 1000), op("2025-01-01", "buy", ETF, 10, 1500)])
    est = estimate_sale(h.lots_of(ETF), amount=3000, price=200)
    assert est.units == 15 and est.cost == pytest.approx(1750) and est.gain == pytest.approx(1250)
    assert est.tax == pytest.approx(1250 * 0.19)
    assert est.tax_rate_on_proceeds == pytest.approx(1250 * 0.19 / 3000)
    with pytest.raises(ValueError, match="only 20"):
        estimate_sale(h.lots_of(ETF), amount=5000, price=200)


def test_estimate_sale_at_a_loss_saves_tax_only_against_prior_gains() -> None:
    lots = replay([op("2024-01-01", "buy", ETF, 10, 2000)]).lots
    assert estimate_sale(lots, 1000, 100).tax == 0
    assert estimate_sale(lots, 1000, 100, prior_base=10_000).tax == pytest.approx(-1000 * 0.21)
    assert math.isclose(estimate_sale(lots, 0, 100).gain, 0)
