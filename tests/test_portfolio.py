"""Portfolio domain object: validation, views, reports and executable orders."""

from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import pytest

from aquifer import DEFAULT_GROUP, Asset, CollapsedBandError, Portfolio, RebalanceReport
from aquifer.engine.rebalance import LOCKED, RebalanceConfig, plan_rebalance

SEEDS = list(range(40))

#: Transfers among free funds are priced by their days out of the market (KNOWN_ISSUES R22).
FUNDS = RebalanceConfig(transfer_cost=0.0008)


def spanish_portfolio() -> Portfolio:
    return Portfolio.of(
        Asset("FUND_A", 0.25, 33_000.0, 0.0, "funds", "Global equity fund"),
        Asset("FUND_B", 0.20, 17_000.0, 0.0, "funds", "Bond fund"),
        Asset("FUND_C", 0.15, 14_000.0, 0.0, "funds", "EM fund"),
        Asset("ETF_X", 0.25, 21_000.0, 0.001, None, "S&P 500 ETF"),
        Asset("ETF_Y", 0.15, 15_000.0, 0.001, None, "Gold ETF"),
    )


def random_portfolio(seed: int) -> tuple[Portfolio, float]:
    rng = np.random.default_rng(80_000 + seed)
    n = int(rng.integers(2, 15))
    w = rng.dirichlet(np.ones(n))
    w[-1] = 1.0 - math.fsum(w[:-1])
    values = 10.0 ** rng.uniform(2, 5) * w * rng.lognormal(0.0, 0.4, n)
    labels = rng.choice(np.array(["funds", "plans", "-"]), n)
    assets = [
        Asset(f"A{i}", float(w[i]), float(values[i]), float(10.0 ** rng.uniform(-4, -2)),
              None if labels[i] == "-" else str(labels[i]))
        for i in range(n)
    ]
    cash = 0.0 if seed % 2 == 0 else float(values.sum() * rng.uniform(0.0, 0.2))
    return Portfolio.from_assets(assets), cash


def check_orders(pf: Portfolio, report: RebalanceReport, tol: float) -> None:
    out: defaultdict[str, float] = defaultdict(float)
    into: defaultdict[str, float] = defaultdict(float)
    for order in report.orders:
        assert order.amount > 0.0
        into[order.target] += order.amount
        if order.kind == "transfer":
            assert order.source is not None and order.source != order.target
            source, target = pf[order.source], pf[order.target]
            assert not source.locked and source.transfer_group == target.transfer_group
            out[order.source] += order.amount
        else:
            assert order.source is None
    for line in report.lines:
        assert out[line.id] == pytest.approx(line.sell, abs=tol)
        assert into[line.id] == pytest.approx(line.buy, abs=tol)
    contributed = math.fsum(o.amount for o in report.contributions)
    assert contributed == pytest.approx(report.cash_inflow, abs=tol)


# --------------------------------------------------------------------------- #
# Validation and views
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "kwargs",
    [
        {"id": ""},
        {"target_weight": 1.5},
        {"target_weight": -0.1},
        {"value": -1.0},
        {"cost": math.nan},
        {"transfer_group": ""},
    ],
)
def test_invalid_asset_raises(kwargs: dict[str, object]) -> None:
    params: dict[str, object] = {"id": "X", "target_weight": 0.5}
    params.update(kwargs)
    with pytest.raises(ValueError):
        Asset(**params)  # type: ignore[arg-type]


def test_invalid_portfolio_raises() -> None:
    with pytest.raises(ValueError):
        Portfolio(())
    with pytest.raises(ValueError):
        Portfolio.of(Asset("A", 0.5), Asset("A", 0.5))
    with pytest.raises(ValueError):
        Portfolio.of(Asset("A", 0.5), Asset("B", 0.4))
    with pytest.raises(TypeError):
        Portfolio(("not an asset",))  # type: ignore[arg-type]


def test_views_follow_asset_order() -> None:
    pf = spanish_portfolio()
    assert pf.ids == ("FUND_A", "FUND_B", "FUND_C", "ETF_X", "ETF_Y")
    np.testing.assert_allclose(pf.targets, [0.25, 0.20, 0.15, 0.25, 0.15])
    np.testing.assert_array_equal(pf.group_ids, [0, 0, 0, LOCKED, LOCKED])
    assert pf.total_value == 100_000.0
    np.testing.assert_allclose(pf.weights, [0.33, 0.17, 0.14, 0.21, 0.15])
    assert pf["ETF_X"].locked and not pf["FUND_A"].locked
    assert len(pf) == 5 and [a.id for a in pf] == list(pf.ids)
    with pytest.raises(KeyError):
        pf["NOPE"]


def test_default_group_is_a_single_pool() -> None:
    pf = Portfolio.of(Asset("A", 0.6, 70.0, 0.001), Asset("B", 0.4, 30.0, 0.001))
    assert pf["A"].transfer_group == DEFAULT_GROUP
    np.testing.assert_array_equal(pf.group_ids, [0, 0])
    report = pf.rebalance()
    plan = plan_rebalance(pf.targets, pf.values, 0.0, pf.costs)
    np.testing.assert_allclose(report.plan.final_values, plan.final_values, atol=1e-12)


def test_functional_updates() -> None:
    pf = spanish_portfolio()
    moved = pf.with_values({"FUND_A": 30_000.0})
    assert moved["FUND_A"].value == 30_000.0 and pf["FUND_A"].value == 33_000.0
    retargeted = pf.with_targets({"FUND_A": 0.20, "FUND_B": 0.25})
    assert retargeted["FUND_B"].target_weight == 0.25
    with pytest.raises(KeyError):
        pf.with_values({"NOPE": 1.0})
    with pytest.raises(ValueError):
        pf.with_targets({"FUND_A": 0.5})  # no longer sums to 1


# --------------------------------------------------------------------------- #
# Reports and orders
# --------------------------------------------------------------------------- #


def test_spanish_example_orders() -> None:
    pf = spanish_portfolio()
    report = pf.rebalance(2_000.0, RebalanceConfig(transfer_cost=0.001))
    assert all(o.source is None or o.source.startswith("FUND") for o in report.orders)
    assert all(line.sell == 0.0 for line in report.lines if line.id.startswith("ETF"))
    assert report.transfers and report.contributions
    (only,) = report.contributions
    assert (only.kind, only.target, only.source) == ("contribution", "ETF_X", None)
    assert only.amount == pytest.approx(2_000.0, rel=1e-12)
    check_orders(pf, report, tol=1e-6)


@pytest.mark.parametrize("seed", SEEDS)
def test_orders_reproduce_the_plan(seed: int) -> None:
    pf, cash = random_portfolio(seed)
    report = pf.rebalance(cash)
    check_orders(pf, report, tol=1e-6 * max(1.0, pf.total_value * 1e-6))


@pytest.mark.parametrize("seed", SEEDS)
def test_report_lines_match_the_plan(seed: int) -> None:
    pf, cash = random_portfolio(seed)
    report = pf.rebalance(cash)
    plan = report.plan
    for i, line in enumerate(report.lines):
        assert line.id == pf.ids[i]
        assert (line.buy, line.sell) == (plan.buys[i], plan.sells[i])
        assert line.final_value == plan.final_values[i]
        assert line.unresolved == plan.unresolved[i]
        expected = (
            "breached_high" if plan.breached_high[i]
            else "breached_low" if plan.breached_low[i] else "ok"
        )
        assert line.status == expected
    assert report.unresolved_ids == tuple(pf.ids[i] for i in np.flatnonzero(plan.unresolved))


@pytest.mark.parametrize("seed", range(10))
def test_apply_round_trip(seed: int) -> None:
    pf, cash = random_portfolio(seed)
    report = pf.rebalance(cash)
    after = pf.apply(report)
    np.testing.assert_allclose(after.values, report.plan.final_values, rtol=0, atol=0)
    np.testing.assert_allclose(after.weights, [ln.final_weight for ln in report.lines], atol=1e-12)
    assert after.total_value == pytest.approx(pf.total_value + cash, rel=1e-12)


def test_apply_rejects_foreign_or_stale_reports() -> None:
    pf = spanish_portfolio()
    report = pf.rebalance(1_000.0, FUNDS)
    with pytest.raises(ValueError):
        Portfolio.of(Asset("A", 1.0, 10.0)).apply(report)
    with pytest.raises(ValueError):
        pf.with_values({"FUND_A": 1.0}).apply(report)


def test_summary_mentions_every_asset_and_order() -> None:
    pf = spanish_portfolio()
    text = pf.rebalance(2_000.0, FUNDS).summary()
    for asset_id in pf.ids:
        assert asset_id in text
    assert "Orders:" in text and "transfer" in text and "contribution" in text
    assert "FUND_A -> FUND_B" in text
    assert "Diluted" in text


def test_collapsed_band_names_the_assets() -> None:
    """Free funds with no transfer cost would trade on any deviation (KNOWN_ISSUES M11)."""
    with pytest.raises(CollapsedBandError) as err:
        spanish_portfolio().rebalance(1_000.0)
    assert err.value.labels == ("FUND_A", "FUND_B", "FUND_C")
    assert "FUND_A" in str(err.value)


def test_line_shows_the_diluted_weight_used_by_the_status() -> None:
    """A portfolio on target that doubles with an inflow is breached low (KNOWN_ISSUES M10)."""
    pf = Portfolio.of(Asset("A", 0.4, 40.0, 0.001), Asset("B", 0.6, 60.0, 0.001, None))
    line = pf.rebalance(100.0).line("A")
    assert line.weight == pytest.approx(0.4)
    assert line.pre_trade_weight == pytest.approx(0.2)
    assert line.status == "breached_low" and line.pre_trade_weight < line.lower_band


def test_numeric_strings_are_stored_as_floats() -> None:
    """CSV input arrives as text (KNOWN_ISSUES M12)."""
    asset = Asset("X", "0.5", "5000", "0.001")  # type: ignore[arg-type]
    assert (asset.target_weight, asset.value, asset.cost) == (0.5, 5000.0, 0.001)
    assert all(isinstance(x, float) for x in (asset.target_weight, asset.value, asset.cost))
    pf = Portfolio.of(asset, Asset("Y", 0.5, 5000.0, 0.001))
    assert pf.rebalance(100.0).line("X").final_value > 5000.0
    with pytest.raises(ValueError):
        Asset("X", 0.5, "five")  # type: ignore[arg-type]


def test_rebalance_rejects_negative_cash() -> None:
    with pytest.raises(ValueError):
        spanish_portfolio().rebalance(-1.0)
