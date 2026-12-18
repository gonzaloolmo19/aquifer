r"""Formal invariants of the joint band-aware rebalancing policy.

* Cash accounting: buys − sells = C, and wealth is preserved.
* Repair: with sales enabled, every final weight lies inside its outer band and
  every breached asset ends inside its inner buffer.
* Minimality: transit volume equals the lower bound :math:`\max(S, B - c, 0)\,V`,
  and never exceeds the sequential "inflow first, transfer later" policy.
* Tie-break: the surplus is spread by capped waterfilling; without breaches the
  result is exactly :func:`solve_waterfilling`.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from aquifer.engine.leland import effective_costs, impulse_band
from aquifer.engine.rebalance import (
    CollapsedBandError,
    RebalanceConfig,
    RebalancePlan,
    compute_bands,
    minimal_internal_transfer,
    plan_rebalance,
)
from aquifer.engine.waterfilling import solve_waterfilling

FloatArray = NDArray[np.float64]
Case = tuple[FloatArray, FloatArray, float, FloatArray, RebalanceConfig]

SEEDS = list(range(50))
MONEY_TOL = 1e-7
WEIGHT_TOL = 1e-9


def random_case(seed: int) -> Case:
    """Random portfolio drifted away from target so that bands break in both directions.

    Even seeds have no inflow; odd seeds have an inflow of 0.1 %–30 % of wealth.
    Every third seed derives κ from a fixed cost; the others use a random manual κ.
    Seeds ≡ 2 (mod 4) halve the largest position to exercise the deficit regime (B > S + c).
    """
    rng = np.random.default_rng(30_000 + seed)
    n = int(rng.integers(2, 30))
    w = rng.dirichlet(np.full(n, rng.uniform(0.5, 3.0)))
    costs = 10.0 ** rng.uniform(-4.0, -2.0, n)
    scale = 10.0 ** rng.uniform(2.0, 6.0)
    drifted = w * rng.lognormal(0.0, rng.uniform(0.1, 0.5), n)
    if seed % 4 == 2:
        drifted[int(np.argmax(w))] *= 0.5  # a crash in the largest position: big forced buys
    v = scale * drifted / drifted.sum()
    c = 0.0 if seed % 2 == 0 else float(scale * rng.uniform(1e-3, 0.3))
    if seed % 3 == 0:
        cfg = RebalanceConfig(fixed_cost=float(scale * 10.0 ** rng.uniform(-6.0, -3.0)))
    else:
        cfg = RebalanceConfig(buffer_ratio=float(rng.uniform(0.0, 1.0)))
    return w, v, c, costs, cfg


def run(seed: int) -> tuple[RebalancePlan, Case]:
    case = random_case(seed)
    w, v, c, k, cfg = case
    return plan_rebalance(w, v, c, k, cfg), case


def lower_bound(plan: RebalancePlan, c: float, wealth: float) -> tuple[float, float, float]:
    """Re-derive (S, B, c) from the specification's boxes, in weight units."""
    b, p = plan.bands, plan.pre_trade_weights
    breached = plan.breached_high | plan.breached_low
    lo = np.where(breached, b.inner_lower, np.minimum(b.lower, p))
    hi = np.where(breached, b.inner_upper, np.maximum(b.upper, p))
    y = np.clip(p, lo, hi)
    return (
        math.fsum(np.maximum(p - y, 0.0)),
        math.fsum(np.maximum(y - p, 0.0)),
        c / wealth,
    )


def sequential_transit(case: Case) -> float:
    """Reference sequential policy: waterfill the inflow, then the c = 0 transfer."""
    w, v, c, k, cfg = case
    post = v + (solve_waterfilling(w, v, c) if c > 0.0 else 0.0)
    total = math.fsum(post)
    bands = compute_bands(w, k, cfg, portfolio_value=total)
    sol = minimal_internal_transfer(post / total, w, bands, breach_tol=cfg.breach_tol)
    return sol.transit_volume * total


# --------------------------------------------------------------------------- #
# Invariants over random portfolios
# --------------------------------------------------------------------------- #


def test_random_cases_exercise_all_regimes() -> None:
    """Coverage guard: breaches occur, and both funding regimes (E ≥ 0, E < 0) appear."""
    n_breached = n_surplus = n_deficit = 0
    for seed in SEEDS:
        plan, case = run(seed)
        if not (plan.breached_high.any() or plan.breached_low.any()):
            continue
        n_breached += 1
        s, b, c = lower_bound(plan, case[2], math.fsum(case[1]) + case[2])
        n_surplus += c + s - b > 0.0
        n_deficit += c + s - b < 0.0
    assert n_breached >= 30
    assert n_surplus >= 5
    assert n_deficit >= 5
    # Strict joint < sequential gains are covered deterministically by
    # test_joint_order_avoids_sales_that_sequential_needs.


@pytest.mark.parametrize("seed", SEEDS)
def test_cash_accounting(seed: int) -> None:
    plan, (_, v, c, *_rest) = run(seed)
    wealth = math.fsum(v) + c
    tol = MONEY_TOL * max(1.0, wealth * 1e-6)
    assert abs(math.fsum(plan.buys) - math.fsum(plan.sells) - c) < tol
    assert abs(math.fsum(plan.final_values) - wealth) < tol
    assert np.all(plan.buys >= 0.0)
    assert np.all(plan.sells >= 0.0)
    assert np.all(plan.final_values >= 0.0)
    np.testing.assert_array_equal(plan.trades, plan.buys - plan.sells)
    np.testing.assert_array_equal(plan.final_values, v + plan.trades)


@pytest.mark.parametrize("seed", SEEDS)
def test_final_weights_inside_outer_bands(seed: int) -> None:
    plan, _ = run(seed)
    x = plan.final_values / math.fsum(plan.final_values)
    assert np.all(x >= plan.bands.lower - WEIGHT_TOL)
    assert np.all(x <= plan.bands.upper + WEIGHT_TOL)
    assert not plan.unresolved.any()


@pytest.mark.parametrize("seed", SEEDS)
def test_breached_assets_end_inside_inner_buffer(seed: int) -> None:
    plan, _ = run(seed)
    x = plan.final_values / math.fsum(plan.final_values)
    breached = plan.breached_high | plan.breached_low
    assert np.all(x[breached] >= plan.bands.inner_lower[breached] - WEIGHT_TOL)
    assert np.all(x[breached] <= plan.bands.inner_upper[breached] + WEIGHT_TOL)


@pytest.mark.parametrize("seed", SEEDS)
def test_transit_volume_equals_lower_bound(seed: int) -> None:
    r"""Transit equals :math:`\max(S, B - c, 0)\cdot V`, with S and B from the clip step."""
    plan, (_, v, c, *_rest) = run(seed)
    wealth = math.fsum(v) + c
    s, b, cf = lower_bound(plan, c, wealth)
    expected = max(s, b - cf, 0.0) * wealth
    assert plan.transit_volume == pytest.approx(expected, rel=1e-9, abs=MONEY_TOL)


@pytest.mark.parametrize("seed", SEEDS)
def test_joint_never_sells_more_than_sequential(seed: int) -> None:
    plan, case = run(seed)
    assert plan.transit_volume <= sequential_transit(case) + MONEY_TOL


@pytest.mark.parametrize("seed", SEEDS)
def test_trades_follow_funding_regime(seed: int) -> None:
    """Surplus (E > 0): only breached-high assets sell. Deficit (E < 0): only breached-low buy."""
    plan, (_, v, c, *_rest) = run(seed)
    wealth = math.fsum(v) + c
    s, b, cf = lower_bound(plan, c, wealth)
    tol = MONEY_TOL * max(1.0, wealth * 1e-6)
    if cf + s - b > 0.0:
        assert np.all(plan.breached_high[plan.sells > tol])
    elif cf + s - b < 0.0:
        assert np.all(plan.breached_low[plan.buys > tol])


@pytest.mark.parametrize("seed", SEEDS)
def test_surplus_split_is_stationary(seed: int) -> None:
    r"""On free receivers (strictly inside their room) :math:`w_i^* - x_i` is constant."""
    plan, (w, v, c, *_rest) = run(seed)
    wealth = math.fsum(v) + c
    b, p = plan.bands, plan.pre_trade_weights
    breached = plan.breached_high | plan.breached_low
    lo = np.where(breached, b.inner_lower, np.minimum(b.lower, p))
    hi = np.where(breached, b.inner_upper, np.maximum(b.upper, p))
    y = np.clip(p, lo, hi)
    x = plan.final_values / wealth
    s, bb, cf = lower_bound(plan, c, wealth)
    if cf + s - bb > 0.0:
        free = (x > y + WEIGHT_TOL) & (x < hi - WEIGHT_TOL)
    elif cf + s - bb < 0.0:
        free = (x < y - WEIGHT_TOL) & (x > lo + WEIGHT_TOL)
    else:
        return
    if free.sum() >= 2:
        assert float(np.ptp((w - x)[free])) < 1e-9


@pytest.mark.parametrize("seed", range(20))
def test_without_breaches_equals_waterfilling(seed: int) -> None:
    """Small drift and a small inflow: no band breaks, so the plan is plain waterfilling."""
    rng = np.random.default_rng(40_000 + seed)
    n = int(rng.integers(2, 20))
    w = rng.dirichlet(np.ones(n))
    v = 1e5 * w * rng.uniform(0.99, 1.01, n)
    c = float(0.01 * v.sum())
    plan = plan_rebalance(w, v, c, np.full(n, 1e-2))
    assert not (plan.breached_high.any() or plan.breached_low.any())
    assert plan.transit_volume == 0.0
    np.testing.assert_allclose(plan.trades, solve_waterfilling(w, v, c), rtol=1e-9, atol=1e-6)


@pytest.mark.parametrize("seed", SEEDS)
def test_sales_disabled_never_sells(seed: int) -> None:
    w, v, c, k, cfg = random_case(seed)
    no_sales = RebalanceConfig(
        allow_sales=False, buffer_ratio=cfg.buffer_ratio, fixed_cost=cfg.fixed_cost
    )
    plan = plan_rebalance(w, v, c, k, no_sales)
    reference = plan_rebalance(w, v, c, k, cfg)
    assert np.all(plan.sells == 0.0)
    assert plan.transit_volume == 0.0
    assert not plan.sales_executed
    assert math.fsum(plan.buys) == pytest.approx(c, abs=MONEY_TOL)
    np.testing.assert_array_equal(plan.breached_high, reference.breached_high)
    np.testing.assert_array_equal(plan.breached_low, reference.breached_low)
    # Breached-high assets cannot be repaired without selling.
    assert np.all(plan.unresolved[plan.breached_high])


# --------------------------------------------------------------------------- #
# Closed-form scenarios
# --------------------------------------------------------------------------- #

# Hand-computed scenarios use the optional legacy clip [0.15, 0.25]·w* with tiny costs,
# so every band sits on its clip floor (Δ = 0.15·w*) and κ = 0.7 is set manually.
LEGACY = RebalanceConfig(buffer_ratio=0.7, clip_min_ratio=0.15, clip_max_ratio=0.25)
TINY = 1e-5
FOUR = np.full(4, 0.25)
FOUR_K = np.full(4, TINY)  # Δ = 0.15 · 0.25 = 0.0375 under LEGACY


def test_joint_order_avoids_sales_that_sequential_needs() -> None:
    """Counterexample: the sequential policy sells 0.629; the joint one sells nothing."""
    w, v, c = np.array([0.1, 0.6, 0.3]), np.array([8.0, 58.0, 34.0]), 2.0
    k = np.full(3, TINY)
    plan = plan_rebalance(w, v, c, k, LEGACY)
    seq = sequential_transit((w, v, c, k, LEGACY))

    assert seq == pytest.approx(0.629, abs=1e-9)
    assert plan.transit_volume == 0.0
    assert plan.breached_low.tolist() == [True, False, False]
    # Asset 0 lifted to its inner buffer 0.1 − 0.7·0.015 = 0.0895; the rest goes toward w*.
    assert plan.final_values[0] / 102.0 == pytest.approx(0.0895, abs=1e-12)
    np.testing.assert_allclose(plan.buys, [1.129, 0.871, 0.0], atol=1e-9)


@pytest.mark.parametrize("kappa", [0.0, 0.7, 1.0])
def test_breached_high_lands_on_inner_buffer_edge(kappa: float) -> None:
    """Asset 0 at 30 % (> 28.75 %) returns to 25 % + κ·3.75 %; the rest level up evenly."""
    v = np.array([300.0, 700.0 / 3, 700.0 / 3, 700.0 / 3])
    plan = plan_rebalance(FOUR, v, 0.0, FOUR_K, RebalanceConfig(buffer_ratio=kappa, clip_min_ratio=0.15, clip_max_ratio=0.25))
    edge = 0.25 + kappa * 0.0375
    x = plan.final_values / 1000.0
    assert plan.breached_high.tolist() == [True, False, False, False]
    assert x[0] == pytest.approx(edge, abs=1e-12)
    np.testing.assert_allclose(x[1:], (1.0 - edge) / 3.0, atol=1e-12)
    assert plan.transit_volume == pytest.approx((0.30 - edge) * 1000.0, abs=1e-9)


def test_buy_side_deficit_is_raised_from_in_band_assets() -> None:
    """Asset 0 at 15 % (< 21.25 %) needs B = 7.375 %; S = c = 0, so the others sell evenly."""
    v = np.array([150.0, 850.0 / 3, 850.0 / 3, 850.0 / 3])
    plan = plan_rebalance(FOUR, v, 0.0, FOUR_K, LEGACY)
    x = plan.final_values / 1000.0
    assert plan.breached_low.tolist() == [True, False, False, False]
    assert x[0] == pytest.approx(0.25 - 0.7 * 0.0375, abs=1e-12)
    np.testing.assert_allclose(x[1:], (1.0 - x[0]) / 3.0, atol=1e-12)
    assert np.all(x[1:] >= 0.2125)
    assert plan.transit_volume == pytest.approx(73.75, abs=1e-9)


def test_partial_cash_reduces_but_does_not_remove_sales() -> None:
    """Same breach with C = 30: cash covers part of the forced buy, transit = B·V − C."""
    v = np.array([150.0, 850.0 / 3, 850.0 / 3, 850.0 / 3])
    plan = plan_rebalance(FOUR, v, 30.0, FOUR_K, LEGACY)
    total = 1030.0
    b = 0.25 - 0.7 * 0.0375 - 150.0 / total
    assert plan.transit_volume == pytest.approx(b * total - 30.0, abs=1e-9)
    assert plan.final_values[0] / total == pytest.approx(0.25 - 0.7 * 0.0375, abs=1e-12)


def test_inflow_resolves_breach_without_sales() -> None:
    """[60, 40] with C = 20: asset 1 is breached after dilution, and cash alone restores [60, 60]."""
    w, k = np.array([0.5, 0.5]), np.full(2, TINY)
    plan = plan_rebalance(w, np.array([60.0, 40.0]), 20.0, k, LEGACY)
    assert plan.breached_low.tolist() == [False, True]
    assert not plan.sales_executed
    assert not plan.unresolved.any()
    np.testing.assert_allclose(plan.final_values, [60.0, 60.0], atol=1e-12)


def test_zero_inflow_two_assets_closed_form() -> None:
    """Without inflow: 60 % → 50 % + 0.7·7.5 % = 55.25 %, transit 4.75."""
    w, k = np.array([0.5, 0.5]), np.full(2, TINY)
    plan = plan_rebalance(w, np.array([60.0, 40.0]), 0.0, k, LEGACY)
    np.testing.assert_allclose(plan.final_values, [55.25, 44.75], atol=1e-12)
    np.testing.assert_allclose(plan.trades, [-4.75, 4.75], atol=1e-12)
    assert plan.transit_volume == pytest.approx(4.75)
    assert plan.sales_executed


def test_sales_disabled_with_insufficient_cash_levels_shortfalls() -> None:
    """Two equally short assets share C = 10 evenly; every breach stays unresolved."""
    v = np.array([150.0, 150.0, 350.0, 350.0])
    plan = plan_rebalance(FOUR, v, 10.0, FOUR_K, RebalanceConfig(allow_sales=False, buffer_ratio=0.7, clip_min_ratio=0.15, clip_max_ratio=0.25))
    np.testing.assert_allclose(plan.buys, [5.0, 5.0, 0.0, 0.0], atol=1e-12)
    assert plan.unresolved.all()
    assert plan.transit_volume == 0.0


def test_sales_disabled_with_enough_cash_cures_low_breaches() -> None:
    w, k = np.array([0.5, 0.5]), np.full(2, TINY)
    no_sales = RebalanceConfig(
        allow_sales=False, buffer_ratio=0.7, clip_min_ratio=0.15, clip_max_ratio=0.25
    )
    plan = plan_rebalance(w, np.array([60.0, 40.0]), 20.0, k, no_sales)
    assert not plan.unresolved.any()
    np.testing.assert_allclose(plan.final_values, [60.0, 60.0], atol=1e-12)


def test_default_bands_trade_to_the_outer_boundary() -> None:
    """Proportional costs only (F = 0): Leland's policy, the breached asset lands on w* + Δ."""
    k = np.full(4, 0.001)
    delta = float(compute_bands(FOUR, k).delta[0])
    expected = math.cbrt(3 * 0.002 * (0.25 * 0.75) ** 2 / (4 * 1.5))  # k_eff = k + counter-leg
    assert delta == pytest.approx(expected, rel=1e-12)
    v = 1000.0 * np.array([0.25 + 1.5 * delta, *([0.25 - 0.5 * delta] * 3)])
    plan = plan_rebalance(FOUR, v, 0.0, k)
    assert plan.breached_high.tolist() == [True, False, False, False]
    assert plan.final_values[0] / 1000.0 == pytest.approx(0.25 + delta, abs=1e-12)
    assert plan.transit_volume == pytest.approx(500.0 * delta, abs=1e-9)


@pytest.mark.parametrize("wealth", [1e5, 1e6])
def test_fixed_cost_lands_on_the_inner_target(wealth: float) -> None:
    """With F > 0 the breached asset returns to w* + u with κ = u/U < 1 from the impulse band."""
    k = np.full(4, 0.002)
    cfg = RebalanceConfig(fixed_cost=4.0)
    bands = compute_bands(FOUR, k, cfg, portfolio_value=wealth)
    outer, inner = impulse_band(0.25, float(effective_costs(FOUR, k)[0]), 1.5, 4.0 / wealth)
    assert bands.delta[0] == pytest.approx(outer, rel=1e-12)
    assert bands.kappa[0] == pytest.approx(inner / outer, rel=1e-12)
    assert 0.0 < bands.kappa[0] < 1.0
    big = float(bands.delta[0])
    v = wealth * np.array([0.25 + 1.2 * big, *([0.25 - 0.4 * big] * 3)])
    plan = plan_rebalance(FOUR, v, 0.0, k, cfg)
    assert plan.final_values[0] / wealth == pytest.approx(0.25 + inner, abs=1e-12)


def test_kappa_grows_with_portfolio_value() -> None:
    """A fixed fee matters less for a larger portfolio, so the target moves toward the edge."""
    k, cfg = np.full(4, 0.002), RebalanceConfig(fixed_cost=4.0)
    kappas = [float(compute_bands(FOUR, k, cfg, portfolio_value=v).kappa[0]) for v in (1e4, 1e5, 1e6)]
    assert kappas[0] < kappas[1] < kappas[2] < 1.0


def test_fixed_cost_requires_portfolio_value() -> None:
    with pytest.raises(ValueError):
        compute_bands(FOUR, np.full(4, 0.001), RebalanceConfig(fixed_cost=4.0))


# --------------------------------------------------------------------------- #
# Edge cases and validation
# --------------------------------------------------------------------------- #


def test_portfolio_on_target_does_nothing() -> None:
    plan = plan_rebalance(FOUR, np.full(4, 250.0), 0.0, FOUR_K)
    assert np.all(plan.trades == 0.0)
    assert not plan.sales_executed


def test_single_asset_receives_the_inflow() -> None:
    plan = plan_rebalance(np.array([1.0]), np.array([123.0]), 7.0, [0.001])
    assert plan.final_values[0] == pytest.approx(130.0, abs=1e-12)
    assert plan.transit_volume == 0.0


def test_zero_target_asset_is_fully_liquidated() -> None:
    w = np.array([0.0, 0.5, 0.5])
    plan = plan_rebalance(w, np.array([10.0, 45.0, 45.0]), 0.0, np.full(3, 0.001))
    assert plan.final_values[0] == 0.0
    assert plan.transit_volume == pytest.approx(10.0)
    assert abs(math.fsum(plan.trades)) < MONEY_TOL


def test_frictionless_assets_return_exactly_to_target() -> None:
    """c = 0 collapses the band, so any deviation is a breach and the buffer is w* itself."""
    w = np.array([0.5, 0.5])
    cfg = RebalanceConfig(allow_zero_bands=True)
    plan = plan_rebalance(w, np.array([51.0, 49.0]), 0.0, np.zeros(2), cfg)
    np.testing.assert_allclose(plan.final_values, [50.0, 50.0], atol=1e-12)


def test_collapsed_band_is_refused_by_default() -> None:
    """A zero effective cost is almost always a missing input (KNOWN_ISSUES M11)."""
    w = np.array([0.5, 0.3, 0.2])
    with pytest.raises(CollapsedBandError) as err:
        plan_rebalance(w, np.array([50.0, 30.0, 20.0]), 0.0, np.array([0.0, 0.0, 0.001]),
                       group_ids=[0, 0, -1])
    assert err.value.indices == (0, 1)
    assert isinstance(err.value, ValueError)


@pytest.mark.parametrize(
    "config",
    [
        RebalanceConfig(transfer_cost=0.0008),  # out-of-market days price the transfer
        RebalanceConfig(fixed_cost=1.0),  # a fixed cost alone opens a band
        RebalanceConfig(allow_zero_bands=True),  # explicit opt-in
    ],
)
def test_collapsed_band_check_counts_every_cost(config: RebalanceConfig) -> None:
    w = np.array([0.5, 0.3, 0.2])
    plan = plan_rebalance(w, np.array([50.0, 30.0, 20.0]), 0.0, np.zeros(3), config)
    assert np.all(plan.final_values > 0.0)
    if not config.allow_zero_bands:
        assert np.all(plan.bands.delta > 0.0)


def test_collapsed_band_ignores_zero_and_full_targets() -> None:
    """w* = 0 (liquidate) and w* = 1 (single asset) have no band to lose."""
    bands = compute_bands(np.array([0.0, 1.0]), np.zeros(2))
    np.testing.assert_array_equal(bands.delta, [0.0, 0.0])


def test_counter_leg_cost_keeps_a_free_fund_band_open() -> None:
    """A free fund in a group with a costly member still pays the counter-leg."""
    bands = compute_bands(np.array([0.6, 0.4]), np.array([0.0, 0.002]))
    assert np.all(bands.delta > 0.0)


def test_inner_buffer_lies_within_outer_band() -> None:
    w = np.array([0.05, 0.9, 0.05])
    bands = compute_bands(w, np.full(3, 0.5), RebalanceConfig(buffer_ratio=1.0))
    assert np.all(bands.lower <= bands.inner_lower)
    assert np.all(bands.inner_lower <= w)
    assert np.all(w <= bands.inner_upper)
    assert np.all(bands.inner_upper <= bands.upper)
    assert bands.upper[1] == 1.0  # 0.9 + Δ > 1, projected onto [0, 1]


def test_transfer_rejects_inconsistent_cash_fraction() -> None:
    w = np.array([0.5, 0.5])
    bands = compute_bands(w, np.full(2, 0.001))
    with pytest.raises(ValueError):
        minimal_internal_transfer(np.array([0.5, 0.5]), w, bands, cash_fraction=0.1)
    with pytest.raises(ValueError):
        minimal_internal_transfer(np.array([0.5, 0.5]), w, bands, cash_fraction=1.5)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"buffer_ratio": 1.5},
        {"buffer_ratio": -0.1},
        {"buffer_ratio": math.nan},
        {"tracking_aversion": 0.0},
        {"fixed_cost": -1.0},
        {"transfer_cost": math.nan},
        {"clip_min_ratio": 0.3, "clip_max_ratio": 0.2},
        {"breach_tol": -1.0},
    ],
)
def test_invalid_config_raises(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        RebalanceConfig(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("w", "v", "c", "k"),
    [
        ([0.3, 0.3], [1.0, 1.0], 0.0, [0.001] * 2),  # Σw* ≠ 1
        ([0.5, 0.5], [0.0, 0.0], 0.0, [0.001] * 2),  # empty, no inflow
        ([0.5, 0.5], [1.0, 1.0], 0.0, [0.001]),  # shape mismatch
        ([0.5, 0.5], [1.0, 1.0], -1.0, [0.001] * 2),  # withdrawal
        ([0.5, 0.5], [1.0, 1.0], 0.0, [-0.001] * 2),  # negative cost
    ],
)
def test_invalid_inputs_raise(w: list[float], v: list[float], c: float, k: list[float]) -> None:
    with pytest.raises(ValueError):
        plan_rebalance(w, v, c, k)
