"""Scaled group targets (the default): no transfer ping-pong in squeezed fund groups.

KNOWN_ISSUES R24. The joint step decides how much each component (a group or a locked
asset) receives. A closed group's composition is then re-decided against its targets
scaled to the money it holds.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from aquifer import Asset, Portfolio
from aquifer.contracts import Plan
from aquifer.engine.rebalance import (
    LOCKED,
    RebalanceConfig,
    RebalancePlan,
    compute_bands,
    plan_rebalance,
)

FloatArray = NDArray[np.float64]

#: The shield study's plan: world fund, two locked factor ETFs, trend fund.
W = np.array([0.55, 0.15, 0.15, 0.15])
G = np.array([0, LOCKED, LOCKED, 0])
K = np.array([0.0, 0.0005, 0.0005, 0.0])
CFG = RebalanceConfig(transfer_cost=0.0008, fixed_cost=2.0)
ABS = RebalanceConfig(transfer_cost=0.0008, fixed_cost=2.0, group_targets="absolute")


def squeezed(world: float, trend: float) -> FloatArray:
    """430k portfolio in early 2005: the small cap value ETF far above its band.

    ``world + trend`` must be 64.65 so the weights add up to 100 %.
    """
    return np.array([world, 22.49, 12.86, trend]) / 100.0 * 430_000.0


def direction(plan: RebalancePlan) -> str:
    if plan.sells[0] > 0.0:
        return "world->trend"
    if plan.sells[3] > 0.0:
        return "trend->world"
    return "none"


@pytest.mark.parametrize(("cfg", "reverses"), [(ABS, True), (CFG, False)])
def test_squeezed_group_does_not_ping_pong(cfg: RebalanceConfig, reverses: bool) -> None:
    """2005, historical path of docs/SHIELD.md: the world fund breaches low first."""
    v = squeezed(50.50, 14.15)  # world just below its absolute band (50.58 %)
    first = plan_rebalance(W, v, 0.0, K, cfg, group_ids=G)
    # A month of drift against the fund that was sold (0.2 % of its value).
    after = first.final_values.copy()
    seller = 3 if first.sells[3] > 0.0 else 0
    after[seller] *= 0.998
    second = plan_rebalance(W, after, 0.0, K, cfg, group_ids=G)
    reversed_ = direction(first) != "none" and direction(second) not in ("none", direction(first))
    assert reversed_ is reverses


def test_scaled_mode_keeps_the_group_on_its_scaled_targets() -> None:
    v = squeezed(50.50, 14.15)
    plan = plan_rebalance(W, v, 0.0, K, CFG, group_ids=G)
    assert plan.unresolved[0]  # honest: the world fund stays just below its absolute band
    total = math.fsum(plan.final_values)
    funds = plan.final_values[[0, 3]] / total
    share = funds / funds.sum()
    # The split is inside the scaled bands: 55 : 15 of whatever the group holds.
    bands = plan.bands.delta[[0, 3]] / funds.sum()
    assert np.all(np.abs(share - np.array([55, 15]) / 70) <= bands + 1e-12)


@pytest.mark.parametrize("seed", range(60))
def test_scaled_mode_changes_only_the_split_inside_groups(seed: int) -> None:
    """Component totals, closure and locked assets are those of the joint step."""
    rng = np.random.default_rng(90_000 + seed)
    n = int(rng.integers(3, 12))
    w = rng.dirichlet(np.ones(n))
    v = 1e5 * w * rng.lognormal(0.0, 0.4, n)
    c = 0.0 if seed % 2 else float(v.sum() * rng.uniform(0.0, 0.1))
    k = 10.0 ** rng.uniform(-4, -2.5, n)
    g = rng.integers(-1, 3, n)
    fixed = float(rng.choice([0.0, 5.0]))
    a = plan_rebalance(w, v, c, k, RebalanceConfig(fixed_cost=fixed, group_targets="absolute"),
                       group_ids=g)
    s = plan_rebalance(w, v, c, k, RebalanceConfig(fixed_cost=fixed), group_ids=g)
    assert math.fsum(s.trades) == pytest.approx(c, abs=1e-6)
    assert np.all(s.sells[g == LOCKED] == 0.0)
    np.testing.assert_allclose(s.final_values[g == LOCKED], a.final_values[g == LOCKED],
                               rtol=0, atol=1e-6)
    for label in np.unique(g[g >= 0]):
        members = g == label
        assert math.fsum(s.final_values[members]) == pytest.approx(
            math.fsum(a.final_values[members]), abs=1e-6
        )
    assert np.all(s.final_values >= -1e-9)


@pytest.mark.parametrize("seed", range(40))
def test_replanning_without_moves_trades_nothing(seed: int) -> None:
    """Executing a plan and asking again, with no price move and no cash, gives no order."""
    rng = np.random.default_rng(91_000 + seed)
    n = int(rng.integers(3, 10))
    w = rng.dirichlet(np.ones(n))
    v = 1e5 * w * rng.lognormal(0.0, 0.5, n)
    k = 10.0 ** rng.uniform(-4, -2.5, n)
    g = rng.integers(-1, 2, n)
    cfg = RebalanceConfig(fixed_cost=float(rng.choice([0.0, 5.0])))
    first = plan_rebalance(w, v, float(rng.uniform(0, 5e3)), k, cfg, group_ids=g)
    second = plan_rebalance(w, first.final_values, 0.0, k, cfg, group_ids=g)
    assert second.transit_volume <= 1e-9 * math.fsum(v)


@pytest.mark.parametrize("seed", range(20))
def test_single_pool_is_unchanged(seed: int) -> None:
    rng = np.random.default_rng(92_000 + seed)
    n = int(rng.integers(2, 10))
    w = rng.dirichlet(np.ones(n))
    v = 1e4 * w * rng.lognormal(0.0, 0.4, n)
    k = 10.0 ** rng.uniform(-4, -2.5, n)
    cfg = RebalanceConfig(fixed_cost=2.0)
    a = plan_rebalance(w, v, 100.0, k, RebalanceConfig(fixed_cost=2.0, group_targets="absolute"))
    b = plan_rebalance(w, v, 100.0, k, cfg)
    np.testing.assert_array_equal(a.final_values, b.final_values)


def test_group_targets_is_validated() -> None:
    with pytest.raises(ValueError, match="group_targets"):
        RebalanceConfig(group_targets="relative")  # type: ignore[arg-type]


# ----------------------------------------------------------------- band multiplier


def test_band_scale_widens_only_that_asset() -> None:
    base = compute_bands(W, K, CFG, 100_000.0, G)
    wide = compute_bands(W, K, CFG, 100_000.0, G, band_scale=[1.0, 1.0, 1.0, 2.0])
    np.testing.assert_allclose(wide.delta, base.delta * [1, 1, 1, 2], rtol=1e-12)
    np.testing.assert_allclose(wide.kappa, base.kappa, rtol=1e-12)
    with pytest.raises(ValueError, match="band_scale"):
        compute_bands(W, K, CFG, 100_000.0, G, band_scale=[1.0, 1.0, 1.0, 0.0])


def test_a_wider_shield_band_holds_a_transfer_back() -> None:
    """The shield is 5 points over target: transferred with its own band, kept with ×2."""
    v = np.array([50.0, 15.0, 15.0, 20.0]) * 1000.0
    normal = plan_rebalance(W, v, 0.0, K, CFG, group_ids=G)
    wide = plan_rebalance(W, v, 0.0, K, CFG, group_ids=G, band_scale=[1, 1, 1, 2])
    assert normal.sells[3] > 0.0
    assert wide.transit_volume == 0.0


def test_band_multiplier_flows_from_plan_and_portfolio() -> None:
    pf = Portfolio.of(
        Asset("A", 0.85, 85.0, 0.001, band_multiplier=1.0),
        Asset("B", 0.15, 15.0, 0.001, band_multiplier=2.0),
    )
    np.testing.assert_array_equal(pf.band_multipliers, [1.0, 2.0])
    with pytest.raises(ValueError):
        Asset("C", 0.5, band_multiplier=0.0)
    plan = Plan.model_validate({
        "schema_version": 1,
        "assets": [
            {"isin": "ZZ0000000016", "kind": "fund", "target_weight": 0.85},
            {"isin": "ZZ0000000024", "kind": "fund", "target_weight": 0.15, "band_multiplier": 2},
        ],
    })
    assert plan.to_portfolio({}).band_multipliers.tolist() == [1.0, 2.0]
    assert plan.policy.to_config().group_targets == "scaled"
