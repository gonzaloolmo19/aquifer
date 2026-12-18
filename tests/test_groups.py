r"""Closed transfer groups (e.g. Spanish fund traspasos) and locked assets (e.g. ETFs).

These tests pin down the joint algorithm on its own, i.e. ``group_targets="absolute"``.
Its L0/L1 guarantees are stated against the plain targets. The default ``"scaled"``
mode re-decides each group's composition afterwards; ``tests/test_scaled_groups.py``
covers it.

* Regression: with no groups the new algorithm reproduces the former single-pool
  algorithm, kept below verbatim as an oracle, except where the former one left
  avoidable breaches.
* Closure: money never leaves a group; locked assets are never sold.
* Accounting and the transit lower bound hold for random group layouts.
* Closed-form Spanish scenarios: traspasos between funds, inflows to ETFs, the
  priority of cash for breaches that no transfer can repair, and overflow of a
  closed group.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from numpy.typing import NDArray

from aquifer.engine.leland import effective_costs, proportional_halfwidths
from aquifer.engine.rebalance import (
    LOCKED,
    Bands,
    RebalanceConfig,
    RebalancePlan,
    compute_bands,
    minimal_internal_transfer,
    plan_rebalance,
)
from aquifer.engine.waterfilling import solve_capped_waterfilling

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
GroupCase = tuple[FloatArray, FloatArray, float, FloatArray, RebalanceConfig, IntArray | None]

SEEDS = list(range(50))
MONEY_TOL = 1e-7
ABSOLUTE = RebalanceConfig(group_targets="absolute")


def reference_single_pool(
    p: FloatArray, w_star: FloatArray, bands: Bands, c: float, allow_sales: bool
) -> FloatArray:
    """The former single-pool ``minimal_internal_transfer``, kept as a regression oracle."""
    high = p > bands.upper + 1e-12
    low = p < bands.lower - 1e-12
    breached = high | low
    lo = np.where(breached, bands.inner_lower, np.minimum(bands.lower, p))
    hi = np.where(breached, bands.inner_upper, np.maximum(bands.upper, p))
    if not allow_sales:
        lo = np.where(high, p, lo)
        hi = np.where(high, p, hi)
    y = np.clip(p, lo, hi)
    forced_sell = np.maximum(p - y, 0.0)
    forced_buy = np.maximum(y - p, 0.0)
    excess = c + math.fsum(forced_sell) - math.fsum(forced_buy)
    if excess >= 0.0:
        room = np.where(forced_sell > 0.0, 0.0, hi - y)
        add, _ = solve_capped_waterfilling(w_star - y, excess, room)
        return y + add
    if allow_sales:
        room = np.where(forced_buy > 0.0, 0.0, y - lo)
        cut, _ = solve_capped_waterfilling(y - w_star, -excess, room)
        return y - cut
    add, _ = solve_capped_waterfilling(forced_buy, c, forced_buy)
    return p + add


def random_case(seed: int, grouped: bool) -> GroupCase:
    """Random drifted portfolio; grouped cases mix up to three groups and locked assets."""
    rng = np.random.default_rng(70_000 + seed)
    n = int(rng.integers(3, 26))
    w = rng.dirichlet(np.full(n, rng.uniform(0.5, 3.0)))
    costs = 10.0 ** rng.uniform(-4.0, -2.0, n)
    scale = 10.0 ** rng.uniform(2.0, 6.0)
    drifted = w * rng.lognormal(0.0, rng.uniform(0.1, 0.5), n)
    if seed % 4 == 2:
        drifted[int(np.argmax(w))] *= 0.5
    v = scale * drifted / drifted.sum()
    c = 0.0 if seed % 2 == 0 else float(scale * rng.uniform(1e-3, 0.3))
    if seed % 3 == 0:
        cfg = RebalanceConfig(
            fixed_cost=float(scale * 10.0 ** rng.uniform(-6.0, -3.0)), group_targets="absolute"
        )
    else:
        cfg = RebalanceConfig(buffer_ratio=float(rng.uniform(0.0, 1.0)), group_targets="absolute")
    groups = rng.integers(-1, 3, n).astype(np.int64) if grouped else None
    return w, v, c, costs, cfg, groups


def run(seed: int, grouped: bool = True) -> tuple[RebalancePlan, GroupCase]:
    case = random_case(seed, grouped)
    w, v, c, k, cfg, g = case
    return plan_rebalance(w, v, c, k, cfg, group_ids=g), case


def expected_transit(plan: RebalancePlan, c_frac: float) -> float:
    """Transit in weight units re-derived from the specification (module docstring)."""
    p, b, gid = plan.pre_trade_weights, plan.bands, plan.group_ids
    breached = plan.breached_high | plan.breached_low
    lo = np.where(breached, b.inner_lower, np.minimum(b.lower, p))
    hi = np.where(breached, b.inner_upper, np.maximum(b.upper, p))
    locked = gid == LOCKED
    lo = np.where(locked, np.maximum(lo, p), lo)
    hi = np.where(locked, np.maximum(hi, lo), hi)
    y = np.clip(p, lo, hi)
    fs, fb = np.maximum(p - y, 0.0), np.maximum(y - p, 0.0)
    # Relaxation toward the outer bands, used only where the inner boxes do not fit.
    up_seller = np.where(fs > 0.0, np.maximum(b.upper - hi, 0.0), 0.0)
    up_other = np.where(fs > 0.0, 0.0, np.maximum(b.upper - hi, 0.0))
    down_seller = np.where(fs > 0.0, np.maximum(lo - b.lower, 0.0), 0.0)
    outer_need = np.where(fb > 0.0, np.maximum(b.lower - p, 0.0), 0.0)
    room = np.where(fs > 0.0, 0.0, hi - y)
    cap = np.where(fb > 0.0, 0.0, y - lo)
    comps = [np.flatnonzero(gid == g) for g in np.unique(gid[gid >= 0])]
    comps += [np.array([i]) for i in np.flatnonzero(locked)]
    full_part = active_sells = 0.0
    deltas, ks, shorts, downs = [], [], [], []
    for idx in comps:
        s, bb, r, k = fs[idx].sum(), fb[idx].sum(), room[idx].sum(), cap[idx].sum()
        if bb - s < 0.0 and s - bb > r + 1e-14:
            # an overflowing group sells only what fits inside
            excess = s - bb - r - up_seller[idx].sum()
            full_part += bb + r + min(max(excess, 0.0), up_other[idx].sum())
        else:
            active_sells += s
            deltas.append(bb - s)
            ks.append(k)
            shorts.append(max(outer_need[idx].sum() - s - k, 0.0))
            downs.append(down_seller[idx].sum())
    delta, kk = np.maximum(np.array(deltas + [0.0]), 0.0), np.array(ks + [0.0])
    hard = np.maximum(delta - kk, 0.0)
    if c_frac >= delta.sum():
        extra = 0.0
    elif c_frac >= hard.sum():
        extra = delta.sum() - c_frac
    else:
        extra = float(np.where(hard > 0.0, kk, delta).sum())
        short = np.where(hard > 0.0, np.array(shorts + [0.0]), 0.0)
        reachable = np.minimum(short, np.array(downs + [0.0])).sum()
        extra += min(max(short.sum() - c_frac, 0.0), reachable)
    return full_part + active_sells + extra


def minimal_violation(plan: RebalancePlan, c_frac: float) -> float:
    """Smallest reachable distance to the outer bands, from group totals only.

    Money never leaves a group, so a group holding more than its upper bands keeps the
    excess. Cash can fill what the groups lack to reach their lower bands. This bound
    uses no part of the algorithm (inner buffers, cases or waterfilling).
    """
    p, b, gid = plan.pre_trade_weights, plan.bands, plan.group_ids
    comps = [np.flatnonzero(gid == g) for g in np.unique(gid[gid >= 0])]
    comps += [np.array([i]) for i in np.flatnonzero(gid == LOCKED)]
    excess = math.fsum(max(p[i].sum() - b.upper[i].sum(), 0.0) for i in comps)
    lacking = math.fsum(max(b.lower[i].sum() - p[i].sum(), 0.0) for i in comps)
    return excess + max(lacking - c_frac, 0.0)


# --------------------------------------------------------------------------- #
# Regression: no groups ⇒ the former single-pool algorithm
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("allow_sales", [True, False])
def test_without_groups_matches_former_algorithm(seed: int, allow_sales: bool) -> None:
    w, v, c, k, cfg, _ = random_case(seed, grouped=False)
    total = math.fsum(v) + c
    bands = compute_bands(w, k, cfg, portfolio_value=total)
    p = v / total
    new = minimal_internal_transfer(p, w, bands, c / total, allow_sales=allow_sales)
    old = reference_single_pool(p, w, bands, c / total, allow_sales)
    short_new = math.fsum(np.maximum(bands.lower - new.weights, 0.0))
    short_old = math.fsum(np.maximum(bands.lower - old, 0.0))
    if short_new < short_old - 1e-12:
        # The only accepted difference: without sales, the former split of scarce cash
        # could leave an avoidable breach (KNOWN_ISSUES R21).
        assert not allow_sales
        return
    np.testing.assert_allclose(new.weights, old, rtol=0.0, atol=1e-12)


@pytest.mark.parametrize("seed", range(20))
def test_one_explicit_group_equals_no_groups(seed: int) -> None:
    w, v, c, k, cfg, _ = random_case(seed, grouped=False)
    a = plan_rebalance(w, v, c, k, cfg)
    b = plan_rebalance(w, v, c, k, cfg, group_ids=np.full(w.size, 7))
    np.testing.assert_allclose(a.final_values, b.final_values, rtol=0.0, atol=1e-9)


# --------------------------------------------------------------------------- #
# Invariants for random group layouts
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("seed", SEEDS)
def test_grouped_cash_accounting(seed: int) -> None:
    plan, (_, v, c, *_rest) = run(seed)
    wealth = math.fsum(v) + c
    tol = MONEY_TOL * max(1.0, wealth * 1e-6)
    assert abs(math.fsum(plan.buys) - math.fsum(plan.sells) - c) < tol
    assert abs(math.fsum(plan.final_values) - wealth) < tol
    assert np.all(plan.final_values >= 0.0)
    np.testing.assert_array_equal(plan.final_values, v + plan.trades)


@pytest.mark.parametrize("seed", SEEDS)
def test_money_never_leaves_a_group(seed: int) -> None:
    plan, (_, v, c, *_rest) = run(seed)
    tol = MONEY_TOL * max(1.0, (math.fsum(v) + c) * 1e-6)
    for label in np.unique(plan.group_ids[plan.group_ids >= 0]):
        members = plan.group_ids == label
        assert math.fsum(plan.trades[members]) >= -tol  # net inflow only (cash)
    assert np.all(plan.sells[plan.group_ids == LOCKED] == 0.0)


@pytest.mark.parametrize("seed", SEEDS)
def test_grouped_transit_matches_specification(seed: int) -> None:
    plan, (_, v, c, *_rest) = run(seed)
    wealth = math.fsum(v) + c
    expected = expected_transit(plan, c / wealth) * wealth
    assert plan.transit_volume == pytest.approx(expected, rel=1e-9, abs=MONEY_TOL)


@pytest.mark.parametrize("fixed_cost", [0.0, 5.0])
@pytest.mark.parametrize("allow_sales", [True, False])
def test_residual_violation_is_minimal(fixed_cost: float, allow_sales: bool) -> None:
    """No breach is left that a legal trade could have avoided (KNOWN_ISSUES R21)."""
    rng = np.random.default_rng(21)
    cfg = RebalanceConfig(
        fixed_cost=fixed_cost, allow_sales=allow_sales, allow_zero_bands=True,
        group_targets="absolute",
    )
    for _ in range(1000):
        n = int(rng.integers(2, 8))
        w = rng.dirichlet(np.full(n, rng.choice([0.5, 2.0, 10.0])))
        wealth = 10.0 ** rng.uniform(3.0, 6.0)
        v = wealth * rng.dirichlet(np.maximum(w, 1e-3) * rng.choice([5.0, 30.0, 200.0]))
        c = float(wealth * rng.choice([0.0, 0.003, 0.01, 0.05, 0.5]))
        k = rng.choice([0.0, 0.0005, 0.001, 0.003], size=n)
        groups = rng.integers(-1, 3, size=n)
        plan = plan_rebalance(w, v, c, k, cfg, group_ids=groups)
        if not allow_sales:
            plan = replace(plan, group_ids=np.full(n, LOCKED))
        total = math.fsum(v) + c
        x = plan.final_values / total
        above = np.maximum(x - plan.bands.upper, 0.0)
        below = np.maximum(plan.bands.lower - x, 0.0)
        violation = math.fsum(above) + math.fsum(below)
        assert violation == pytest.approx(minimal_violation(plan, c / total), abs=1e-9)
        assert math.fsum(plan.trades) == pytest.approx(c, abs=1e-6)


@pytest.mark.parametrize("seed", SEEDS)
def test_unresolved_flags_match_final_weights(seed: int) -> None:
    plan, _ = run(seed)
    x = plan.final_values / math.fsum(plan.final_values)
    outside = (x > plan.bands.upper + 1e-9) | (x < plan.bands.lower - 1e-9)
    inside = (x < plan.bands.upper - 1e-9) & (x > plan.bands.lower + 1e-9)
    assert np.all(plan.unresolved[outside])
    assert not np.any(plan.unresolved[inside])


def test_random_group_layouts_exercise_edge_regimes() -> None:
    """Coverage guard: locked breaches and unresolved assets do occur in the generator."""
    unresolved = locked_breaches = 0
    for seed in SEEDS:
        plan, _ = run(seed)
        unresolved += bool(plan.unresolved.any())
        locked = plan.group_ids == LOCKED
        locked_breaches += bool((plan.breached_high | plan.breached_low)[locked].any())
    assert unresolved >= 5
    assert locked_breaches >= 5


# --------------------------------------------------------------------------- #
# Closed-form Spanish scenarios: funds A, B, C (traspasos) and ETFs X, Y (locked)
# --------------------------------------------------------------------------- #

W5 = np.full(5, 0.2)
K5 = np.full(5, 0.001)
G5 = np.array([0, 0, 0, LOCKED, LOCKED])


def plan5(values: list[float], cash: float = 0.0) -> RebalancePlan:
    return plan_rebalance(W5, np.array(values, dtype=np.float64), cash, K5, ABSOLUTE, group_ids=G5)


def test_overweight_fund_is_transferred_to_other_funds_only() -> None:
    plan = plan5([30.0, 18.0, 18.0, 17.0, 17.0])
    assert plan.sells[0] > 0.0 and np.all(plan.sells[1:] == 0.0)
    assert plan.buys[1] == pytest.approx(plan.buys[2], rel=1e-12)
    assert plan.buys[1] + plan.buys[2] == pytest.approx(plan.sells[0], rel=1e-12)
    np.testing.assert_array_equal(plan.trades[3:], [0.0, 0.0])  # no cash: ETFs untouched
    assert plan.unresolved.tolist() == [False, False, False, True, True]


def test_underweight_etf_receives_the_inflow() -> None:
    plan = plan5([20.0, 20.0, 20.0, 12.0, 20.0], cash=8.0)
    np.testing.assert_allclose(plan.buys, [0.0, 0.0, 0.0, 8.0, 0.0], atol=1e-12)
    assert plan.transit_volume == 0.0


def test_overweight_etf_is_never_sold() -> None:
    plan = plan5([18.0, 18.0, 18.0, 28.0, 18.0])
    assert np.all(plan.trades == 0.0)
    assert plan.unresolved.tolist() == [False, False, False, True, False]


def test_overweight_etf_is_diluted_by_the_inflow() -> None:
    plan = plan5([18.0, 18.0, 18.0, 28.0, 18.0], cash=20.0)
    assert plan.buys[3] == 0.0 and plan.sells[3] == 0.0
    np.testing.assert_allclose(plan.buys[[0, 1, 2, 4]], 5.0, atol=1e-9)


def test_cash_goes_first_to_breaches_no_transfer_can_repair() -> None:
    """ETF X (locked) needs more than the cash: all cash to X; fund A is fed by traspasos."""
    v = np.array([14.0, 22.0, 22.0, 15.0, 27.0])
    plan = plan_rebalance(W5, v, 1.0, K5, ABSOLUTE, group_ids=G5)
    assert plan.buys[3] == pytest.approx(1.0, abs=1e-12)  # every cent of cash to the ETF
    assert plan.sells[1] == pytest.approx(plan.sells[2], rel=1e-12) and plan.sells[1] > 0.0
    assert plan.buys[0] == pytest.approx(plan.sells[1] + plan.sells[2], rel=1e-12)
    assert plan.final_values[0] / 101.0 == pytest.approx(plan.bands.lower[0], abs=1e-12)
    assert plan.unresolved.tolist() == [False, False, False, True, True]


def test_overflowing_closed_group_keeps_the_excess() -> None:
    """Funds hold 70 % against a 60 % target: B and C fill up, A keeps what does not fit."""
    v = np.array([30.0, 21.0, 19.0, 15.0, 15.0])
    plan = plan_rebalance(W5, v, 0.0, K5, ABSOLUTE, group_ids=G5)
    up = plan.bands.upper
    np.testing.assert_allclose(plan.final_values[1:3] / 100.0, up[1:3], atol=1e-12)
    room = (up[1] - 0.21) + (up[2] - 0.19)
    assert plan.sells[0] == pytest.approx(room * 100.0, abs=1e-9)
    assert plan.unresolved.tolist() == [True, False, False, True, True]


def test_cash_reaches_the_outer_band_before_the_inner_buffer() -> None:
    """430.3 + 106.6 of the 600 suffice for both low assets, so neither stays outside."""
    w, v = np.array([0.3, 0.3, 0.4]), np.array([9700.0, 4020.0, 6280.0])
    cfg = RebalanceConfig(fixed_cost=5.0, group_targets="absolute")
    plan = plan_rebalance(w, v, 600.0, np.full(3, 0.001), cfg, group_ids=[LOCKED, LOCKED, 0])
    lower = plan.bands.lower * 20_600.0
    np.testing.assert_array_equal(plan.unresolved, [True, False, False])
    assert plan.final_values[1] == pytest.approx(lower[1], rel=1e-12)
    assert plan.buys[2] == pytest.approx(600.0 - (lower[1] - 4020.0), rel=1e-9)


def test_overflowing_group_fills_its_funds_to_the_outer_band() -> None:
    """The low fund absorbs up to its outer band; only the true excess stays in the other."""
    w, v = np.array([0.4, 0.3, 0.3]), np.array([5800.0, 12_000.0, 2200.0])
    cfg = RebalanceConfig(fixed_cost=5.0, group_targets="absolute")
    plan = plan_rebalance(w, v, 200.0, np.full(3, 0.001), cfg, group_ids=[0, 0, LOCKED])
    top = plan.bands.upper * 20_200.0
    assert plan.final_values[0] == pytest.approx(top[0], rel=1e-12)
    assert plan.final_values[1] == pytest.approx(17_800.0 - top[0], rel=1e-12)
    np.testing.assert_array_equal(plan.unresolved, [False, True, True])


def test_two_groups_never_mix() -> None:
    """Funds {A, B} and pension plans {P1, P2}: each group only trades internally."""
    w = np.full(4, 0.25)
    plan = plan_rebalance(w, np.array([33.0, 17.0, 17.0, 33.0]), 0.0, np.full(4, 0.001),
                          ABSOLUTE, group_ids=np.array([0, 0, 1, 1]))
    assert plan.sells[0] == pytest.approx(plan.buys[1], rel=1e-12) and plan.sells[0] > 0.0
    assert plan.sells[3] == pytest.approx(plan.buys[2], rel=1e-12) and plan.sells[3] > 0.0


# --------------------------------------------------------------------------- #
# Bands with groups
# --------------------------------------------------------------------------- #


def test_effective_costs_use_the_group_counter_leg() -> None:
    w = np.array([0.3, 0.2, 0.25, 0.25])
    k = np.array([0.001, 0.003, 0.002, 0.004])
    keff = effective_costs(w, k, transfer_cost=0.0005, group_ids=np.array([0, 0, 1, LOCKED]))
    assert keff[0] == pytest.approx(0.001 + 0.003 + 0.0005, rel=1e-12)  # counter-leg = B
    assert keff[1] == pytest.approx(0.003 + 0.001 + 0.0005, rel=1e-12)
    assert keff[2] == 0.002  # alone in its group: never transferred
    assert keff[3] == 0.004  # locked: bought with cash only


def test_locked_asset_band_uses_its_own_cost() -> None:
    w, k = np.array([0.4, 0.3, 0.3]), np.array([0.001, 0.001, 0.002])
    bands = compute_bands(w, k, group_ids=np.array([0, 0, LOCKED]))
    expected = proportional_halfwidths(np.array([0.3]), np.array([0.002]), 1.5)[0]
    assert bands.delta[2] == pytest.approx(expected, rel=1e-12)
