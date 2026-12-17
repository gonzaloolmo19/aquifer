r"""Validation of the band formulas against published results.

Benchmarks (see ``docs/references.md``):

* Leland (1999/2000), RPF-290, Table I: exact single-asset boundaries.
* Leland, Sec. IX: exact two-asset corner points.
* Guasoni & Muhle-Karbe (2013), eq. (3.26), and Muhle-Karbe, Reppen & Soner
  (2017), eq. (4.15): closed-form single-asset half-widths.
* Altarovici, Muhle-Karbe & Soner (2015), eq. (2.5): fixed-cost band.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aquifer.engine.leland import (
    asymptotic_ratio,
    calculate_leland_band,
    effective_costs,
    impulse_band,
    leland_halfwidth,
    proportional_halfwidths,
)

REL = 1e-12

# Leland Table I: w* = 0.6, sigma^2 = 0.04; key (k, lambda) -> exact (w_min, w_max).
LELAND_TABLE_I = {
    (0.001, 1.0): (0.562, 0.633),
    (0.005, 1.0): (0.533, 0.655),
    (0.010, 1.0): (0.513, 0.669),
    (0.050, 1.0): (0.436, 0.725),
    (0.100, 1.0): (0.381, 0.775),
    (0.001, 10.0): (0.583, 0.616),
    (0.005, 10.0): (0.571, 0.627),
}


def leland_single_asset(k: float, lam: float, w: float = 0.6, var: float = 0.04) -> float:
    """Leland's setting: a riskless asset absorbs the deviation (q = σ²(1−w)², v = σ²)."""
    return leland_halfwidth(w, k, lam, var * (1.0 - w) ** 2, var)


# --------------------------------------------------------------------------- #
# Proportional band vs published results
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("k", "lam"), list(LELAND_TABLE_I))
def test_reproduces_leland_table_i(k: float, lam: float) -> None:
    """The asymptotic half-width is within 4 % of Leland's exact one when k/λ ≤ 0.01."""
    lo, hi = LELAND_TABLE_I[(k, lam)]
    exact = 0.5 * (hi - lo)
    approx = leland_single_asset(k, lam)
    tol = 0.04 if k / lam <= 0.01 else 0.20
    assert abs(approx - exact) / exact <= tol
    assert approx <= exact  # the asymptotics are on the narrow side throughout


def test_reproduces_leland_two_asset_cross_section() -> None:
    """Leland Sec. IX base case: the per-asset band matches the exact cross-section at w2 = w2*."""
    w = np.array([0.4, 0.4])
    sig = np.array([0.2, 0.2])
    cov = np.array([[0.04, 0.2 * 0.04], [0.2 * 0.04, 0.04]])
    q = np.diag(cov) - 2.0 * cov @ w + w @ cov @ w  # Leland eq. (3)
    delta = leland_halfwidth(0.4, 0.01, 1.30, float(q[0]), float(sig[0] ** 2))
    # Exact boundary (corners X=(.462,.462), Y=(.478,.322), Z=(.332,.332), V=(.322,.478))
    # crosses w2 = 0.4 at w1 ≈ 0.327 and 0.469.
    assert 0.4 - delta == pytest.approx(0.327, abs=0.005)
    assert 0.4 + delta == pytest.approx(0.469, abs=0.005)


@pytest.mark.parametrize("seed", range(20))
def test_matches_published_closed_forms(seed: int) -> None:
    """Muhle-Karbe–Reppen–Soner (one-way cost k) and Guasoni–Muhle-Karbe (spread ε = 2k), λ = γ/2."""
    rng = np.random.default_rng(seed)
    pi, k, gamma = rng.uniform(0.05, 0.95), 10.0 ** rng.uniform(-5, -2), rng.uniform(1, 10)
    sigma = rng.uniform(0.05, 0.5)
    ours = leland_halfwidth(pi, k, gamma / 2.0, sigma**2 * (1 - pi) ** 2, sigma**2)
    mrs = math.cbrt(3.0 * k / (2.0 * gamma) * pi**2 * (1 - pi) ** 2)
    gmk = math.cbrt(3.0 / (4.0 * gamma) * pi**2 * (1 - pi) ** 2) * math.cbrt(2.0 * k)
    assert ours == pytest.approx(mrs, rel=1e-12)
    assert ours == pytest.approx(gmk, rel=1e-12)


@pytest.mark.parametrize("seed", range(20))
def test_fully_invested_band_is_volatility_free(seed: int) -> None:
    """Pro-rata absorption: q = (1−w)²v, so the half-width does not depend on σ."""
    rng = np.random.default_rng(100 + seed)
    w, k, lam = rng.uniform(0.01, 0.99), 10.0 ** rng.uniform(-5, -2), rng.uniform(0.5, 10)
    closed = float(proportional_halfwidths(np.array([w]), np.array([k]), lam)[0])
    for v in (0.001, 0.04, 0.5):
        assert leland_halfwidth(w, k, lam, (1 - w) ** 2 * v, v) == pytest.approx(closed, rel=REL)


@pytest.mark.parametrize("seed", range(20))
def test_scaling_laws(seed: int) -> None:
    """k^{1/3}, λ^{−1/3}, dependence on k/λ only (Leland Sec. VIII), symmetry w ↔ 1−w."""
    rng = np.random.default_rng(200 + seed)
    w, k, lam = rng.uniform(0.01, 0.99), 10.0 ** rng.uniform(-5, -2), rng.uniform(0.5, 10)

    def band(wi: float, ki: float, li: float) -> float:
        return float(proportional_halfwidths(np.array([wi]), np.array([ki]), li)[0])

    base = band(w, k, lam)
    assert band(w, 8 * k, lam) == pytest.approx(2 * base, rel=REL)
    assert band(w, k, 8 * lam) == pytest.approx(base / 2, rel=REL)
    assert band(w, 3 * k, 3 * lam) == pytest.approx(base, rel=REL)
    assert band(1 - w, k, lam) == pytest.approx(base, rel=1e-9)


def test_spec_formula_was_too_narrow() -> None:
    """Regression record: the former spec formula gave 0.0105 where Leland's exact value is 0.0355."""
    exact = 0.5 * (0.633 - 0.562)
    old_spec = math.cbrt(3 * 0.001 * 0.6 * 0.4 * (0.4 * 0.2) ** 2 / (2 * 2.0))
    assert exact / old_spec > 3.0
    assert leland_single_asset(0.001, 1.0) == pytest.approx(exact, rel=0.02)


# --------------------------------------------------------------------------- #
# Inner/outer band with a fixed cost
# --------------------------------------------------------------------------- #


def average_cost(u: float, big_u: float, theta: float, k: float, f: float) -> float:
    """Renewal-reward average cost g(u, U) / A (module docstring)."""
    return (big_u**2 + u**2) / 6.0 + theta * (f + k * (big_u - u)) / (big_u**2 - u**2)


@pytest.mark.parametrize("seed", range(20))
def test_impulse_band_without_fixed_cost_is_the_proportional_band(seed: int) -> None:
    rng = np.random.default_rng(300 + seed)
    w, k, lam = rng.uniform(0.01, 0.99), 10.0 ** rng.uniform(-5, -2), rng.uniform(0.5, 10)
    outer, inner = impulse_band(w, k, lam, 0.0)
    closed = float(proportional_halfwidths(np.array([w]), np.array([k]), lam)[0])
    assert outer == pytest.approx(closed, rel=REL)
    assert inner == outer  # kappa = 1: trade to the boundary


@pytest.mark.parametrize("seed", range(20))
def test_impulse_band_without_proportional_cost_matches_amks(seed: int) -> None:
    """Altarovici–Muhle-Karbe–Soner (2015), eq. (2.5): ((12/γ) π²(1−π)² F/W)^{1/4}, trade to target."""
    rng = np.random.default_rng(400 + seed)
    w, gamma, f = rng.uniform(0.01, 0.99), rng.uniform(1, 10), 10.0 ** rng.uniform(-7, -3)
    outer, inner = impulse_band(w, 0.0, gamma / 2.0, f)
    assert outer == pytest.approx((12.0 / gamma * w**2 * (1 - w) ** 2 * f) ** 0.25, rel=REL)
    assert inner == 0.0


@pytest.mark.parametrize("seed", range(30))
def test_impulse_band_is_the_global_minimiser(seed: int) -> None:
    """The (u, U) returned beat every point of a dense grid of the renewal-reward cost."""
    rng = np.random.default_rng(500 + seed)
    w, k, lam = rng.uniform(0.05, 0.95), 10.0 ** rng.uniform(-4, -2), rng.uniform(0.5, 10)
    f = 10.0 ** rng.uniform(-7, -4)
    theta = (w * (1 - w)) ** 2 / lam
    outer, inner = impulse_band(w, k, lam, f)
    assert 0.0 <= inner <= outer
    best = average_cost(inner, outer, theta, k, f)
    grid_u = np.linspace(1e-6, 3 * outer, 400)
    for big_u in grid_u:
        us = np.linspace(0.0, big_u * (1 - 1e-6), 200)
        assert np.min(average_cost(us, big_u, theta, k, f)) >= best * (1 - 1e-9)  # type: ignore[arg-type]


def test_impulse_band_monotonicity() -> None:
    """A larger fixed cost widens the outer band and pulls the target inward (κ falls)."""
    w, k, lam = 0.3, 0.002, 1.5
    prev_outer, prev_kappa = 0.0, 1.0 + 1e-12
    for f in (1e-8, 1e-7, 1e-6, 1e-5, 1e-4):
        outer, inner = impulse_band(w, k, lam, f)
        assert outer > prev_outer
        assert inner / outer < prev_kappa
        prev_outer, prev_kappa = outer, inner / outer


def test_impulse_band_worked_example() -> None:
    """w = 30 %, λ = 1.5, k = 0.2 %, F = 4: κ ≈ 0.29 at 100 k, ≈ 0.55 at 1 M."""
    outer_s, inner_s = impulse_band(0.3, 0.002, 1.5, 4 / 1e5)
    outer_l, inner_l = impulse_band(0.3, 0.002, 1.5, 4 / 1e6)
    assert inner_s / outer_s == pytest.approx(0.285, abs=0.005)
    assert inner_l / outer_l == pytest.approx(0.547, abs=0.005)
    assert outer_s > outer_l > impulse_band(0.3, 0.002, 1.5, 0.0)[0]


# --------------------------------------------------------------------------- #
# Effective costs, diagnostics and the band wrapper
# --------------------------------------------------------------------------- #


def test_effective_costs_add_the_counter_leg() -> None:
    w = np.array([0.5, 0.3, 0.2])
    k = np.array([0.001, 0.002, 0.004])
    keff = effective_costs(w, k, transfer_cost=0.0005)
    expected0 = 0.001 + (0.3 * 0.002 + 0.2 * 0.004) / 0.5 + 0.0005
    assert keff[0] == pytest.approx(expected0, rel=REL)
    np.testing.assert_allclose(effective_costs(np.array([1.0]), np.array([0.003])), [0.003])


def test_asymptotic_ratio() -> None:
    np.testing.assert_allclose(asymptotic_ratio([0.001, 0.01], 2.0), [0.0005, 0.005])


def test_calculate_leland_band_default_has_no_clip() -> None:
    lower, upper, delta = calculate_leland_band(0.05, 0.002)
    expected = math.cbrt(3 * 0.002 * (0.05 * 0.95) ** 2 / (4 * 1.5))
    assert delta == pytest.approx(expected, rel=REL)
    assert delta / 0.05 > 0.25  # the old [0.15, 0.25]·w* clip would have cut it
    assert (lower, upper) == pytest.approx((0.05 - delta, 0.05 + delta), rel=REL)


def test_calculate_leland_band_optional_clip_and_projection() -> None:
    _, _, clipped = calculate_leland_band(0.05, 0.002, clip_min_ratio=0.15, clip_max_ratio=0.25)
    assert clipped == pytest.approx(0.25 * 0.05)
    lower, upper, _ = calculate_leland_band(0.97, 0.5)
    assert upper == 1.0 and lower < 0.97


class TestEdgeCases:
    @pytest.mark.parametrize("w", [0.0, 1.0, -0.2, 1.3])
    def test_degenerate_weight_collapses(self, w: float) -> None:
        assert calculate_leland_band(w, 0.001) == (w, w, 0.0)
        assert impulse_band(w, 0.001, 1.5, 1e-5) == (0.0, 0.0)

    def test_zero_costs_collapse(self) -> None:
        assert calculate_leland_band(0.4, 0.0) == (0.4, 0.4, 0.0)
        assert impulse_band(0.4, 0.0, 1.5, 0.0) == (0.0, 0.0)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"friction": -0.001},
            {"tracking_aversion": 0.0},
            {"w_target": math.nan},
            {"friction": math.inf},
            {"clip_min_ratio": 0.3, "clip_max_ratio": 0.2},
            {"clip_max_ratio": math.nan},
        ],
    )
    def test_invalid_band_arguments_raise(self, kwargs: dict[str, float]) -> None:
        params: dict[str, float] = {"w_target": 0.4, "friction": 0.001}
        params.update(kwargs)
        with pytest.raises(ValueError):
            calculate_leland_band(**params)

    def test_invalid_impulse_arguments_raise(self) -> None:
        with pytest.raises(ValueError):
            impulse_band(0.4, 0.001, 1.5, -1e-6)
        with pytest.raises(ValueError):
            impulse_band(0.4, 0.001, -1.0, 1e-6)
        with pytest.raises(ValueError):
            leland_halfwidth(0.4, 0.001, 1.5, 0.01, 0.0)


@pytest.mark.parametrize("seed", range(50))
def test_impulse_band_meets_the_dai_yao_optimality_conditions(seed: int) -> None:
    """Dai & Yao (2011), Thm 5.2: g(U) = g(u) = k and the area of g - k over [u, U] is f."""
    rng = np.random.default_rng(seed)
    w, lam = float(rng.uniform(0.01, 0.99)), float(10.0 ** rng.uniform(-0.5, 1.2))
    k, f = float(10.0 ** rng.uniform(-5.0, -1.5)), float(10.0 ** rng.uniform(-7.0, -2.0))
    outer, inner = impulse_band(w, k, lam, f)
    a = 2.0 * lam / (3.0 * (w * (1.0 - w)) ** 2)  # driftless solution g(x) = b x - a x^3
    b = a * (outer**2 + outer * inner + inner**2)  # g(outer) = g(inner)
    area = b * (outer**2 - inner**2) / 2.0 - a * (outer**4 - inner**4) / 4.0
    assert b * outer - a * outer**3 == pytest.approx(k, rel=1e-8)
    assert area - k * (outer - inner) == pytest.approx(f, rel=1e-8)
