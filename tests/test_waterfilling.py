r"""Formal invariants of the KKT waterfilling solver.

Properties are checked on reproducible random portfolios (fixed seeds) rather
than hard-coded values:

* primal feasibility: :math:`\sum u = C`, :math:`u \ge 0`;
* stationarity: :math:`D_i - u_i = -\nu^*` on the support;
* dual feasibility: :math:`D_i \le -\nu^*` off the support;
* optimality: agreement with an independent reference solver (bisection).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from aquifer.engine.waterfilling import (
    compute_deficits,
    solve_waterfilling,
    waterfill,
)

FloatArray = NDArray[np.float64]

BUDGET_TOL = 1e-7
KKT_TOL = 1e-6
N_RANDOM = 50
SEEDS = list(range(N_RANDOM))


def random_portfolio(seed: int) -> tuple[FloatArray, FloatArray, float]:
    """Reproducible random portfolio with :math:`\\sum w^* = 1`.

    Varies size (1–40 assets), weight concentration, wealth scale (1 – 1e7),
    drift away from target, empty positions and relative inflow size
    (1e-4 – 10 times total wealth).
    """
    rng = np.random.default_rng(seed)
    n = int(rng.integers(1, 41))
    w = rng.dirichlet(np.full(n, rng.uniform(0.2, 3.0)))
    scale = 10.0 ** rng.uniform(0.0, 7.0)
    drift = rng.lognormal(0.0, rng.uniform(0.05, 1.5), n)
    v = w * drift
    v[rng.random(n) < 0.1] = 0.0
    total = v.sum()
    v = scale * v / total if total > 0.0 else np.full(n, scale / n)
    c = scale * 10.0 ** rng.uniform(-4.0, 1.0)
    return w, v, float(c)


def reference_solution(deficits: FloatArray, cash: float) -> FloatArray:
    r"""Independent reference solver: bisection on :math:`\varphi(\nu)`.

    :math:`\varphi(-\max D) = -C < 0` and :math:`\varphi(C - \min D) \ge C > 0`,
    so the root is bracketed; 200 iterations exhaust ``float64`` precision.
    """
    lo = -float(deficits.max())
    hi = cash - float(deficits.min())
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if np.maximum(deficits + mid, 0.0).sum() < cash:
            lo = mid
        else:
            hi = mid
    return np.maximum(deficits + 0.5 * (lo + hi), 0.0)


# --------------------------------------------------------------------------- #
# Primal feasibility
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("seed", SEEDS)
def test_waterfilling_budget_conservation(seed: int) -> None:
    w, v, c = random_portfolio(seed)
    u = solve_waterfilling(w, v, c)

    assert u.shape == w.shape
    assert u.dtype == np.float64
    assert abs(math.fsum(u) - c) < BUDGET_TOL
    assert np.all(u >= 0.0)


@pytest.mark.parametrize("overweight_pct", [0.5, 1.0, 3.0, 10.0])
def test_waterfilling_no_shorting(overweight_pct: float) -> None:
    """An overweight asset (+50 % … +1000 %) receives not a single cent."""
    w = np.array([0.05, 0.35, 0.30, 0.30])
    rest = np.array([100.0, 100.0, 100.0])
    c = 50.0
    # v0 such that v0 = (1 + p) * w0 * (v0 + sum(rest) + C)  ⇒  closed form:
    factor = (1.0 + overweight_pct) * w[0]
    assert factor < 1.0  # existence requirement: w0 (1 + p) < 1
    v0 = factor * (rest.sum() + c) / (1.0 - factor)
    v = np.concatenate(([v0], rest))

    target_value = w[0] * (v.sum() + c)
    assert v0 / target_value >= 1.0 + overweight_pct - 1e-12  # precondition

    u = solve_waterfilling(w, v, c)
    assert u[0] == 0.0
    assert np.all(u >= 0.0)
    assert abs(math.fsum(u) - c) < BUDGET_TOL


@pytest.mark.parametrize("seed", SEEDS)
def test_waterfilling_no_shorting_random(seed: int) -> None:
    """Every asset that is +300 % overweight receives exactly 0.0."""
    rng = np.random.default_rng(10_000 + seed)
    n = int(rng.integers(6, 30))
    w = rng.dirichlet(np.ones(n))
    v = w * rng.uniform(1e3, 1e6) * rng.lognormal(0.0, 0.3, n)
    c = float(v.sum() * rng.uniform(1e-3, 0.5))

    # Overweight set H with w_H < 0.2 (min w ≤ 1/6 guarantees H ≠ ∅).
    order = np.concatenate(([int(np.argmin(w))], rng.permutation(n)))
    heavy_list: list[int] = []
    for i in order:
        if int(i) not in heavy_list and w[heavy_list + [int(i)]].sum() < 0.2:
            heavy_list.append(int(i))
    heavy = np.array(heavy_list)
    w_h = float(w[heavy].sum())
    # v_i = k w_i (i ∈ H) with k(1 - 4 w_H) ≥ 4 R  ⇒  v_i ≥ 4 w_i (W_tot + C).
    r = float(v.sum() - v[heavy].sum() + c)
    v[heavy] = w[heavy] * 4.5 * r / (1.0 - 4.5 * w_h)

    target_values = w * (v.sum() + c)
    overweight = v >= 4.0 * target_values
    assert overweight[heavy].all()

    u = solve_waterfilling(w, v, c)
    assert np.all(u[overweight] == 0.0)
    assert np.all(u >= 0.0)
    assert abs(math.fsum(u) - c) < BUDGET_TOL


# --------------------------------------------------------------------------- #
# KKT conditions and optimality
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("seed", SEEDS)
def test_waterfilling_kkt_stationarity(seed: int) -> None:
    w, v, c = random_portfolio(seed)
    sol = waterfill(w, v, c)
    u, d = sol.allocation, sol.deficits

    active = u > 0.0
    assert active.any()
    gap = d - u

    # Stationarity: D_i - u_i is the same scalar across the whole support.
    assert float(np.ptp(gap[active])) < KKT_TOL
    if sol.nu is not None:
        # ...and that scalar is exactly -ν*.
        np.testing.assert_allclose(gap[active], -sol.nu, rtol=0.0, atol=KKT_TOL)
        # Dual feasibility (μ_i = -ν* - D_i >= 0) off the support.
        assert np.all(d[~active] <= -sol.nu + KKT_TOL)
        # With Σw* = 1, Σ max(0, D) > C ⇒ ν* < 0 in the active regime.
        assert sol.nu <= KKT_TOL


@pytest.mark.parametrize("seed", SEEDS)
def test_waterfilling_matches_reference_solver(seed: int) -> None:
    w, v, c = random_portfolio(seed)
    u = solve_waterfilling(w, v, c)
    u_ref = reference_solution(compute_deficits(w, v, c), c)
    np.testing.assert_allclose(u, u_ref, rtol=1e-9, atol=KKT_TOL)


@pytest.mark.parametrize("seed", range(10))
def test_waterfilling_is_global_minimum(seed: int) -> None:
    """No random feasible point of the simplex improves the objective."""
    w, v, c = random_portfolio(seed)
    d = compute_deficits(w, v, c)
    u = solve_waterfilling(w, v, c)
    f_star = 0.5 * float(np.sum((u - d) ** 2))

    rng = np.random.default_rng(seed)
    for _ in range(200):
        # Convex combination with a random point of Δ_C: still feasible.
        z = c * rng.dirichlet(np.ones(w.size))
        t = rng.uniform(0.0, 1.0)
        candidate = (1.0 - t) * u + t * z
        f = 0.5 * float(np.sum((candidate - d) ** 2))
        assert f >= f_star - 1e-9 * max(1.0, f_star)


def test_waterfilling_permutation_equivariance() -> None:
    w, v, c = random_portfolio(123)
    perm = np.random.default_rng(0).permutation(w.size)
    np.testing.assert_allclose(
        solve_waterfilling(w[perm], v[perm], c),
        solve_waterfilling(w, v, c)[perm],
        rtol=1e-12,
        atol=1e-9,
    )


def test_waterfilling_small_cash_goes_to_most_underweight() -> None:
    w = np.array([0.25, 0.25, 0.25, 0.25])
    v = np.array([100.0, 80.0, 90.0, 130.0])  # W=400; asset 1 is the most underweight
    u = solve_waterfilling(w, v, 1.0)
    np.testing.assert_array_equal(u, [0.0, 1.0, 0.0, 0.0])


# --------------------------------------------------------------------------- #
# Edge cases
# --------------------------------------------------------------------------- #


class TestEdgeCases:
    def test_zero_cash_returns_zero_vector(self) -> None:
        w, v, _ = random_portfolio(7)
        u = solve_waterfilling(w, v, 0.0)
        assert u.shape == w.shape
        assert np.all(u == 0.0)

    @pytest.mark.parametrize("value", [0.0, 1.0, 12_345.678])
    @pytest.mark.parametrize("cash", [1e-6, 1.0, 1e6])
    def test_single_asset_receives_everything(self, value: float, cash: float) -> None:
        u = solve_waterfilling(np.array([1.0]), np.array([value]), cash)
        assert u.shape == (1,)
        assert abs(u[0] - cash) < BUDGET_TOL

    @pytest.mark.parametrize("seed", range(10))
    def test_perfectly_balanced_portfolio_buys_pro_rata(self, seed: int) -> None:
        r"""If :math:`W = w^* W_{tot}` then :math:`D = w^* C \ge 0` and :math:`u^* = w^* C`."""
        rng = np.random.default_rng(seed)
        n = int(rng.integers(1, 25))
        w = rng.dirichlet(np.ones(n))
        v = w * 1e5
        c = 2_500.0
        u = solve_waterfilling(w, v, c)
        np.testing.assert_allclose(u, w * c, rtol=1e-9, atol=1e-9)
        assert abs(math.fsum(u) - c) < BUDGET_TOL

    def test_empty_portfolio_starts_at_target(self) -> None:
        w = np.array([0.6, 0.3, 0.1])
        u = solve_waterfilling(w, np.zeros(3), 1_000.0)
        np.testing.assert_allclose(u, [600.0, 300.0, 100.0], rtol=0.0, atol=1e-9)

    def test_saturated_remainder_is_proportional_to_weights(self) -> None:
        r"""With :math:`\sum w^* < 1` (cash buffer) a remainder :math:`R > 0` appears."""
        w = np.array([0.2, 0.4, 0.2])  # implicit 20 % held in cash
        v = np.array([10.0, 50.0, 30.0])  # W = 90, C = 110 ⇒ W + C = 200
        c = 110.0
        sol = waterfill(w, v, c)
        # D = [30, 30, 10], 70 covered, R = 40 split 1:2:1.
        np.testing.assert_allclose(sol.deficits, [30.0, 30.0, 10.0])
        assert sol.saturated
        assert sol.nu is None
        np.testing.assert_allclose(sol.allocation, [40.0, 50.0, 20.0], atol=1e-12)
        assert abs(math.fsum(sol.allocation) - c) < BUDGET_TOL

    def test_zero_weight_asset_never_bought(self) -> None:
        w = np.array([0.0, 0.5, 0.5])
        v = np.array([0.0, 40.0, 60.0])
        u = solve_waterfilling(w, v, 30.0)
        assert u[0] == 0.0
        assert abs(math.fsum(u) - 30.0) < BUDGET_TOL

    def test_accepts_python_lists(self) -> None:
        u = solve_waterfilling([0.5, 0.5], [10.0, 0.0], 10.0)  # type: ignore[arg-type]
        np.testing.assert_allclose(u, [0.0, 10.0])

    @pytest.mark.parametrize(
        ("w", "v", "c"),
        [
            ([0.5, 0.5], [1.0, 1.0], -1.0),  # cash withdrawal
            ([0.5, 0.5], [1.0, 1.0], math.inf),
            ([0.5, 0.5], [1.0], 1.0),  # shape mismatch
            ([], [], 1.0),  # empty
            ([[0.5, 0.5]], [[1.0, 1.0]], 1.0),  # 2-D
            ([0.7, 0.7], [1.0, 1.0], 1.0),  # Σw > 1
            ([0.0, 0.0], [1.0, 1.0], 1.0),  # Σw = 0
            ([-0.1, 1.1], [1.0, 1.0], 1.0),  # negative weight
            ([0.5, 0.5], [-1.0, 1.0], 1.0),  # short position
            ([0.5, math.nan], [1.0, 1.0], 1.0),
        ],
    )
    def test_invalid_inputs_raise(self, w: list[float], v: list[float], c: float) -> None:
        with pytest.raises(ValueError):
            solve_waterfilling(np.asarray(w), np.asarray(v), c)


def test_edge_cases() -> None:
    """Aggregate check of the required edge cases (C=0, n=1, balanced portfolio)."""
    w = np.array([0.5, 0.3, 0.2])
    v = np.array([500.0, 300.0, 200.0])

    assert np.all(solve_waterfilling(w, v, 0.0) == 0.0)
    assert abs(solve_waterfilling(np.array([1.0]), np.array([42.0]), 8.0)[0] - 8.0) < BUDGET_TOL
    np.testing.assert_allclose(solve_waterfilling(w, v, 100.0), [50.0, 30.0, 20.0], atol=1e-9)
