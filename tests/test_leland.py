r"""Formal invariants of the Leland / Davis–Norman bands.

* Cube-root law: :math:`\Delta(8c) = 2\,\Delta(c)` and
  :math:`\Delta(8\gamma) = \Delta(\gamma)/2`.
* Symmetry :math:`\Delta(w^*) = \Delta(1 - w^*)` of the unclipped asymptotics.
* Safety clipping confines :math:`\Delta \in [r_{min} w^*, r_{max} w^*]`.
* Degenerate cases return collapsed bands without numerical warnings
  (``filterwarnings = error`` in ``pyproject.toml``).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aquifer.engine.leland import calculate_leland_band, leland_raw_halfwidth

NO_CLIP = {"clip_min_ratio": 0.0, "clip_max_ratio": math.inf}
REL = 1e-12


def random_params(seed: int) -> tuple[float, float, float, float]:
    rng = np.random.default_rng(seed)
    return (
        float(rng.uniform(0.01, 0.99)),  # w*
        float(10.0 ** rng.uniform(-5.0, -1.0)),  # c
        float(rng.uniform(0.01, 1.0)),  # σ_rel
        float(rng.uniform(0.5, 10.0)),  # γ
    )


@pytest.mark.parametrize("seed", range(50))
def test_leland_cube_root_scaling(seed: int) -> None:
    w, c, sigma, gamma = random_params(seed)
    _, _, d1 = calculate_leland_band(w, c, sigma, gamma, **NO_CLIP)
    _, _, d8 = calculate_leland_band(w, 8.0 * c, sigma, gamma, **NO_CLIP)
    assert d1 > 0.0
    assert d8 == pytest.approx(2.0 * d1, rel=REL)


def test_leland_cube_root_scaling_closed_form() -> None:
    r""":math:`w^*=0.5,\ \sigma=0.2,\ \gamma=3,\ c=0.01`: :math:`\Delta^3 = 5\cdot 10^{-5}`."""
    _, _, d1 = calculate_leland_band(0.5, 0.01, 0.2, 3.0, **NO_CLIP)
    _, _, d8 = calculate_leland_band(0.5, 0.08, 0.2, 3.0, **NO_CLIP)
    assert d1 == pytest.approx(math.cbrt(5.0e-5), rel=REL)
    assert d8 == pytest.approx(math.cbrt(4.0e-4), rel=REL)
    assert d8 / d1 == pytest.approx(2.0, rel=REL)


@pytest.mark.parametrize("seed", range(20))
def test_leland_gamma_scaling(seed: int) -> None:
    w, c, sigma, gamma = random_params(seed)
    d1 = leland_raw_halfwidth(w, c, sigma, gamma)
    d8 = leland_raw_halfwidth(w, c, sigma, 8.0 * gamma)
    assert d8 == pytest.approx(d1 / 2.0, rel=REL)


@pytest.mark.parametrize("seed", range(20))
def test_leland_raw_symmetry_in_weight(seed: int) -> None:
    r"""The :math:`w^*(1-w^*)` factor makes the asymptotics symmetric about 1/2."""
    w, c, sigma, gamma = random_params(seed)
    assert leland_raw_halfwidth(w, c, sigma, gamma) == pytest.approx(
        leland_raw_halfwidth(1.0 - w, c, sigma, gamma), rel=1e-9
    )


@pytest.mark.parametrize("seed", range(50))
def test_leland_band_invariants_with_default_clipping(seed: int) -> None:
    w, c, sigma, gamma = random_params(seed)
    lower, upper, delta = calculate_leland_band(w, c, sigma, gamma)

    assert 0.15 * w - 1e-15 <= delta <= 0.25 * w + 1e-15
    assert 0.0 <= lower <= w <= upper <= 1.0
    assert lower == pytest.approx(w - delta, rel=REL)  # Δ ≤ 0.25 w* ⇒ never clipped below
    assert upper == pytest.approx(min(1.0, w + delta), rel=REL)


@pytest.mark.parametrize("seed", range(50))
def test_default_clip_window_cannot_express_full_cube_root_scaling(seed: int) -> None:
    r"""The [0.15, 0.25]·w* window spans a factor 5/3 < 2 = ∛8."""
    w, c, sigma, gamma = random_params(seed)
    _, _, d1 = calculate_leland_band(w, c, sigma, gamma)
    _, _, d8 = calculate_leland_band(w, 8.0 * c, sigma, gamma)
    assert d1 <= d8 <= (0.25 / 0.15) * d1 * (1.0 + REL)


def test_clipping_floor_and_ceiling() -> None:
    w = 0.3
    _, _, tiny = calculate_leland_band(w, 1e-12, 0.2)
    _, _, huge = calculate_leland_band(w, 10.0, 5.0)
    assert tiny == pytest.approx(0.15 * w, rel=REL)
    assert huge == pytest.approx(0.25 * w, rel=REL)


def test_unclipped_value_passes_through() -> None:
    r""":math:`w^*=0.3,\ \sigma=0.2,\ \gamma=3`: :math:`\Delta^3 = 0.0042\,c`, unclipped for :math:`c \in [0.0217, 0.1004]`."""
    w, c = 0.3, 0.05
    lower, upper, delta = calculate_leland_band(w, c, 0.2, 3.0)
    expected = math.cbrt(3.0 * c * w * (1.0 - w) * 0.04 / 6.0)
    assert 0.15 * w < expected < 0.25 * w
    assert delta == pytest.approx(expected, rel=REL)
    assert (lower, upper) == pytest.approx((w - expected, w + expected), rel=REL)


def test_upper_bound_projected_onto_unit_interval() -> None:
    lower, upper, delta = calculate_leland_band(0.95, 10.0, 5.0)
    assert delta == pytest.approx(0.25 * 0.95)
    assert upper == 1.0
    assert lower == pytest.approx(0.95 - delta)


class TestLelandEdgeCases:
    @pytest.mark.parametrize("w", [0.0, 1.0, -0.2, 1.3])
    def test_degenerate_weight_collapses_band(self, w: float) -> None:
        assert calculate_leland_band(w, 0.001, 0.2) == (w, w, 0.0)

    def test_zero_volatility_collapses_band(self) -> None:
        assert calculate_leland_band(0.4, 0.001, 0.0) == (0.4, 0.4, 0.0)

    def test_zero_friction_collapses_band(self) -> None:
        assert calculate_leland_band(0.4, 0.0, 0.2) == (0.4, 0.4, 0.0)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"friction": -0.001},
            {"vol_relative": -0.1},
            {"gamma": 0.0},
            {"gamma": -1.0},
            {"w_target": math.nan},
            {"friction": math.inf},
            {"clip_min_ratio": 0.3, "clip_max_ratio": 0.2},
            {"clip_min_ratio": -0.1},
            {"clip_max_ratio": math.nan},
        ],
    )
    def test_invalid_arguments_raise(self, kwargs: dict[str, float]) -> None:
        params: dict[str, float] = {"w_target": 0.4, "friction": 0.001, "vol_relative": 0.2}
        params.update(kwargs)
        with pytest.raises(ValueError):
            calculate_leland_band(**params)
