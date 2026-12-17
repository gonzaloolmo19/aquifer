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
    solve_capped_waterfilling,
    solve_grouped_waterfilling,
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


# --------------------------------------------------------------------------- #
# Capped waterfilling (box-constrained simplex projection)
# --------------------------------------------------------------------------- #


def random_capped_problem(seed: int) -> tuple[FloatArray, float, FloatArray]:
    """Random deficits, caps (some 0, some infinite) and a feasible budget."""
    rng = np.random.default_rng(20_000 + seed)
    n = int(rng.integers(1, 40))
    scale = 10.0 ** rng.uniform(-2.0, 6.0)
    d = rng.normal(0.0, scale, n)
    caps = rng.uniform(0.0, 2.0 * scale, n)
    caps[rng.random(n) < 0.1] = 0.0
    caps[rng.random(n) < 0.2] = math.inf
    if not np.any(caps > 0.0):
        caps[0] = scale
    finite_capacity = math.fsum(caps[np.isfinite(caps)])
    ceiling = finite_capacity if np.all(np.isfinite(caps)) else finite_capacity + 3.0 * scale
    budget = float(ceiling * rng.uniform(0.01, 0.99))
    return d, budget, caps


def capped_reference(d: FloatArray, budget: float, caps: FloatArray) -> FloatArray:
    """Bisection on the capped φ(ν), independent of the breakpoint algorithm."""
    lo = -float(d.max())
    finite = np.isfinite(caps)
    hi = budget - float(d.min())
    if finite.any():
        hi = max(hi, float(np.max(caps[finite] - d[finite])))
    for _ in range(300):
        mid = 0.5 * (lo + hi)
        if np.clip(d + mid, 0.0, caps).sum() < budget:
            lo = mid
        else:
            hi = mid
    return np.clip(d + 0.5 * (lo + hi), 0.0, caps)


@pytest.mark.parametrize("seed", SEEDS)
def test_capped_waterfilling_feasibility(seed: int) -> None:
    d, budget, caps = random_capped_problem(seed)
    a, _ = solve_capped_waterfilling(d, budget, caps)
    assert abs(math.fsum(a) - budget) < BUDGET_TOL
    assert np.all(a >= 0.0)
    assert np.all(a <= caps)


@pytest.mark.parametrize("seed", SEEDS)
def test_capped_waterfilling_kkt(seed: int) -> None:
    d, budget, caps = random_capped_problem(seed)
    a, nu = solve_capped_waterfilling(d, budget, caps)
    tol = KKT_TOL * max(1.0, float(np.max(np.abs(d))) * 1e-6)
    pinned = caps == 0.0  # a_i = 0 = cap_i: no multiplier condition applies
    free = (a > 0.0) & (a < caps)
    at_zero = (a == 0.0) & ~pinned
    at_cap = (a == caps) & ~pinned
    if free.any():
        np.testing.assert_allclose((d - a)[free], -nu, rtol=0.0, atol=tol)
    assert np.all(d[at_zero] <= -nu + tol)
    assert np.all((d - caps)[at_cap] >= -nu - tol)


@pytest.mark.parametrize("seed", SEEDS)
def test_capped_waterfilling_matches_reference(seed: int) -> None:
    d, budget, caps = random_capped_problem(seed)
    a, _ = solve_capped_waterfilling(d, budget, caps)
    scale = max(1.0, float(np.max(np.abs(d))))
    np.testing.assert_allclose(a, capped_reference(d, budget, caps), rtol=0.0, atol=1e-9 * scale)


@pytest.mark.parametrize("seed", SEEDS)
def test_capped_waterfilling_without_caps_equals_waterfill(seed: int) -> None:
    w, v, c = random_portfolio(seed)
    sol = waterfill(w, v, c)
    a, _ = solve_capped_waterfilling(sol.deficits, c, np.full(w.size, math.inf))
    np.testing.assert_allclose(a, sol.allocation, rtol=1e-9, atol=KKT_TOL)


class TestCappedEdgeCases:
    def test_zero_budget(self) -> None:
        a, _ = solve_capped_waterfilling(np.array([3.0, -1.0]), 0.0, np.array([1.0, 1.0]))
        assert np.all(a == 0.0)

    def test_budget_equal_to_capacity_saturates(self) -> None:
        caps = np.array([1.0, 2.0, 0.5])
        a, _ = solve_capped_waterfilling(np.array([10.0, -5.0, 0.0]), 3.5, caps)
        np.testing.assert_array_equal(a, caps)

    def test_binding_cap_redirects_to_next_deficit(self) -> None:
        # Uncapped: all 6 to asset 0. Capped at 2: the rest levels assets 0..2.
        a, _ = solve_capped_waterfilling(np.array([10.0, 1.0, 0.0]), 6.0, np.array([2.0, 9.0, 9.0]))
        np.testing.assert_allclose(a, [2.0, 2.5, 1.5], atol=1e-12)

    def test_zero_caps_receive_nothing(self) -> None:
        a, _ = solve_capped_waterfilling(np.array([5.0, 1.0]), 1.0, np.array([0.0, math.inf]))
        np.testing.assert_array_equal(a, [0.0, 1.0])

    @pytest.mark.parametrize(
        ("d", "b", "caps"),
        [
            ([1.0, 1.0], 3.0, [1.0, 1.0]),  # infeasible
            ([1.0, 1.0], -1.0, [1.0, 1.0]),
            ([1.0, 1.0], 1.0, [1.0]),
            ([1.0, 1.0], 1.0, [-1.0, 5.0]),
            ([1.0, 1.0], 1.0, [math.nan, 5.0]),
        ],
    )
    def test_invalid_inputs_raise(self, d: list[float], b: float, caps: list[float]) -> None:
        with pytest.raises(ValueError):
            solve_capped_waterfilling(np.asarray(d), b, np.asarray(caps))



# --------------------------------------------------------------------------- #
# Grouped capped waterfilling (bounds on each group's total)
# --------------------------------------------------------------------------- #

GroupedProblem = tuple[FloatArray, float, FloatArray, NDArray[np.int64], FloatArray, FloatArray]


def random_grouped_problem(seed: int) -> GroupedProblem:
    """Random feasible instance: some groups bounded below, some above, some free."""
    rng = np.random.default_rng(60_000 + seed)
    n = int(rng.integers(2, 26))
    m = int(rng.integers(1, min(n, 5) + 1))
    g = np.concatenate((np.arange(m), rng.integers(0, m, n - m))).astype(np.int64)
    rng.shuffle(g)
    d = rng.normal(0.0, 1.0, n)
    caps = rng.uniform(0.0, 2.0, n)
    caps[rng.random(n) < 0.15] = 0.0
    capacity = np.array([caps[g == k].sum() for k in range(m)])
    lower = np.where(rng.random(m) < 0.5, capacity * rng.uniform(0.0, 0.6, m), 0.0)
    upper = np.where(
        rng.random(m) < 0.5, lower + (capacity - lower) * rng.uniform(0.0, 1.0, m), np.inf
    )
    hi = np.minimum(upper, capacity)
    budget = float(lower.sum() + (hi.sum() - lower.sum()) * rng.uniform(0.0, 1.0))
    return d, budget, caps, g, lower, upper


def grouped_reference(
    d: FloatArray, b: float, caps: FloatArray, g: NDArray[np.int64], lo: FloatArray, up: FloatArray
) -> FloatArray:
    """Nested bisection: global level ν, then each bound-active group's own level."""
    m = int(g.max()) + 1
    hi = np.minimum(up, np.array([caps[g == k].sum() for k in range(m)]))

    def tau(level: float, k: int) -> float:
        return float(np.clip(d[g == k] + level, 0.0, caps[g == k]).sum())

    def solve_level(fn: object, target: float) -> float:
        lo_v, hi_v = -float(np.abs(d).max()) - 10.0, float(np.abs(d).max() + caps.max()) + 10.0
        for _ in range(300):
            mid = 0.5 * (lo_v + hi_v)
            if fn(mid) < target:  # type: ignore[operator]
                lo_v = mid
            else:
                hi_v = mid
        return 0.5 * (lo_v + hi_v)

    nu = solve_level(lambda v: sum(min(max(tau(v, k), lo[k]), hi[k]) for k in range(m)), b)
    out = np.clip(d + nu, 0.0, caps)
    for k in range(m):
        t = tau(nu, k)
        if t < lo[k] - 1e-12 or t > hi[k] + 1e-12:
            bound = lo[k] if t < lo[k] else hi[k]
            nu_k = solve_level(lambda v, k=k: tau(v, k), bound)
            out[g == k] = np.clip(d[g == k] + nu_k, 0.0, caps[g == k])
    return out


@pytest.mark.parametrize("seed", SEEDS)
def test_grouped_waterfilling_feasibility(seed: int) -> None:
    d, b, caps, g, lower, upper = random_grouped_problem(seed)
    a, _, _ = solve_grouped_waterfilling(d, b, caps, g, lower, upper)
    assert abs(math.fsum(a) - b) < BUDGET_TOL
    assert np.all(a >= 0.0) and np.all(a <= caps)
    for k in range(int(g.max()) + 1):
        total = math.fsum(a[g == k])
        assert lower[k] - 1e-9 <= total <= upper[k] + 1e-9


@pytest.mark.parametrize("seed", SEEDS)
def test_grouped_waterfilling_kkt(seed: int) -> None:
    d, b, caps, g, lower, upper = random_grouped_problem(seed)
    a, nu, group_nu = solve_grouped_waterfilling(d, b, caps, g, lower, upper)
    tol = 1e-7
    np.testing.assert_allclose(a, np.clip(d + group_nu[g], 0.0, caps), atol=tol)
    for k in range(int(g.max()) + 1):
        total = math.fsum(a[g == k])
        at_lower = total <= lower[k] + 1e-9
        at_upper = total >= upper[k] - 1e-9
        if at_lower and not at_upper:
            assert group_nu[k] >= nu - tol  # pushed to absorb more than the global level
        elif at_upper and not at_lower:
            assert group_nu[k] <= nu + tol
        elif not (at_lower or at_upper):
            free = (a[g == k] > 1e-12) & (a[g == k] < caps[g == k] - 1e-12)
            if free.any():
                assert group_nu[k] == pytest.approx(nu, abs=tol)


@pytest.mark.parametrize("seed", SEEDS)
def test_grouped_waterfilling_matches_nested_bisection(seed: int) -> None:
    d, b, caps, g, lower, upper = random_grouped_problem(seed)
    a, _, _ = solve_grouped_waterfilling(d, b, caps, g, lower, upper)
    np.testing.assert_allclose(a, grouped_reference(d, b, caps, g, lower, upper), atol=1e-8)


@pytest.mark.parametrize("seed", range(20))
def test_grouped_waterfilling_without_bounds_is_capped_waterfilling(seed: int) -> None:
    d, budget, caps = random_capped_problem(seed)
    for g in (np.zeros(d.size, dtype=np.int64), np.arange(d.size, dtype=np.int64)):
        a, _, _ = solve_grouped_waterfilling(d, budget, caps, g)
        ref, _ = solve_capped_waterfilling(d, budget, caps)
        scale = max(1.0, float(np.max(np.abs(d))))
        np.testing.assert_allclose(a, ref, rtol=0.0, atol=1e-9 * scale)


def test_grouped_waterfilling_closed_form() -> None:
    """Group 0 must take at least 2 although its deficits are small; group 1 is capped at 0.5."""
    d = np.array([0.1, 0.1, 3.0, 3.0, 1.0])
    g = np.array([0, 0, 1, 1, 2])
    a, _, _ = solve_grouped_waterfilling(
        d, 4.0, np.full(5, 10.0), g, np.array([2.0, 0.0, 0.0]), np.array([np.inf, 0.5, np.inf])
    )
    np.testing.assert_allclose(a, [1.0, 1.0, 0.25, 0.25, 1.5], atol=1e-12)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"group_lower": [5.0, 0.0]}, "capacity"),  # lower bound above the group's capacity
        ({"group_lower": [1.0, 1.5]}, "budget"),  # sum of lower bounds above the budget
        ({"group_upper": [0.5, 0.5]}, "budget"),  # budget above the bounded capacity
        ({"group_upper": [-1.0, 1.0]}, "upper"),
    ],
)
def test_grouped_waterfilling_infeasible_raises(kwargs: dict[str, list[float]], message: str) -> None:
    d, caps, g = np.zeros(4), np.ones(4), np.array([0, 0, 1, 1])
    with pytest.raises(ValueError, match=message):
        solve_grouped_waterfilling(d, 2.0, caps, g, **kwargs)


@pytest.mark.parametrize("g", [[0, 2], [0, -1], [0.0, 1.0], [0]])
def test_grouped_waterfilling_rejects_bad_labels(g: list[float]) -> None:
    with pytest.raises(ValueError):
        solve_grouped_waterfilling(np.zeros(2), 1.0, np.ones(2), np.asarray(g))
