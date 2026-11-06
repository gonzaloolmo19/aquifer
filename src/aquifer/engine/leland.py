r"""Leland / Davis–Norman no-transaction bands.

Under proportional transaction costs :math:`c_i`, the optimal control of a CRRA
investor with risk aversion :math:`\gamma` is *singular*: no trading occurs
while the weight stays inside a no-transaction region around the target
:math:`w_i^*`, and the minimum trade needed to return to its boundary is made
when it exits. The small-cost asymptotic expansion (:math:`c \to 0`; Leland
2000; Davis & Norman 1990; Janeček & Shreve 2004) gives the half-width

.. math::

    \Delta w_i^* = \left(
        \frac{3\, c_i\, w_i^*(1 - w_i^*)\, \sigma_{rel,i}^2}{2\gamma}
    \right)^{1/3},

the *cube-root law*: :math:`\Delta w^* \propto c^{1/3}`, so multiplying the
friction by 8 doubles the band, and :math:`\Delta w^* \propto \gamma^{-1/3}`.

Stability guard
---------------
The asymptotics degrade away from :math:`c \to 0` and near
:math:`w^* \in \{0, 1\}`, so :math:`\Delta w^*` is clipped to
:math:`[r_{min}\,w^*,\ r_{max}\,w^*]`. With the defaults (0.15, 0.25) the
relative window spans a factor :math:`0.25/0.15 \approx 1.67 < 2`:
**under the default clipping the full scaling**
:math:`c \mapsto 8c \Rightarrow \Delta \mapsto 2\Delta` **can never be observed**;
at least one of the two ends will be clipped.
"""

from __future__ import annotations

import math

__all__ = ["calculate_leland_band", "leland_raw_halfwidth"]


def _require_finite(value: float, name: str) -> float:
    x = float(value)
    if not math.isfinite(x):
        raise ValueError(f"{name} must be finite; got {value!r}")
    return x


def leland_raw_halfwidth(
    w_target: float, friction: float, vol_relative: float, gamma: float = 3.0
) -> float:
    r"""Unclipped asymptotic half-width.

    .. math::

        \Delta w^* = \sqrt[3]{\frac{3\,c\,w^*(1-w^*)\,\sigma_{rel}^2}{2\gamma}}

    Evaluated with :func:`math.cbrt` (a correctly rounded cube root, unlike
    ``x ** (1/3)``, which carries the representation error of 1/3).
    Returns 0 if :math:`w^* \notin (0,1)`, :math:`c = 0` or :math:`\sigma_{rel} = 0`.

    Raises:
        ValueError: Non-finite arguments, :math:`c < 0`, :math:`\sigma_{rel} < 0`
            or :math:`\gamma \le 0`.
    """
    w = _require_finite(w_target, "w_target")
    c = _require_finite(friction, "friction")
    sigma = _require_finite(vol_relative, "vol_relative")
    g = _require_finite(gamma, "gamma")
    if c < 0.0:
        raise ValueError("friction must be >= 0")
    if sigma < 0.0:
        raise ValueError("vol_relative must be >= 0")
    if g <= 0.0:
        raise ValueError("gamma must be > 0")
    if not 0.0 < w < 1.0 or c == 0.0 or sigma == 0.0:
        return 0.0
    return math.cbrt(3.0 * c * w * (1.0 - w) * sigma * sigma / (2.0 * g))


def calculate_leland_band(
    w_target: float,
    friction: float,
    vol_relative: float,
    gamma: float = 3.0,
    clip_min_ratio: float = 0.15,
    clip_max_ratio: float = 0.25,
) -> tuple[float, float, float]:
    r"""No-transaction band :math:`[w^* - \Delta,\ w^* + \Delta]` with safety clipping.

    .. math::

        \Delta = \operatorname{clip}\!\left(
            \sqrt[3]{\frac{3\,c\,w^*(1-w^*)\,\sigma_{rel}^2}{2\gamma}},\
            r_{min}\,w^*,\ r_{max}\,w^*\right)

    The bounds are additionally projected onto :math:`[0, 1]` so the band is
    always a feasible weight interval (this can only bind at the upper end when
    :math:`w^*(1 + r_{max}) > 1`, or at the lower end if :math:`r_{max} > 1`).

    Degenerate cases (collapsed band ``(w*, w*, 0.0)``, no divisions performed):
        * :math:`w^* \le 0` or :math:`w^* \ge 1`: no relative risk to bound.
        * :math:`\sigma_{rel} = 0`: the asset does not drift against the portfolio.
        * :math:`c = 0`: without friction the optimal control is continuous
          rebalancing.

    Args:
        w_target: Target weight :math:`w^*`.
        friction: Proportional transaction cost :math:`c \ge 0` (e.g. 0.001 = 10 bp).
        vol_relative: Relative volatility :math:`\sigma_{rel} \ge 0` of the asset
            against the portfolio.
        gamma: Relative risk aversion :math:`\gamma > 0`.
        clip_min_ratio: :math:`r_{min} \ge 0`, relative lower bound on :math:`\Delta`.
        clip_max_ratio: :math:`r_{max} \ge r_{min}`, relative upper bound
            (``math.inf`` disables it).

    Returns:
        ``(lower_bound, upper_bound, delta)``.

    Raises:
        ValueError: Invalid arguments (see :func:`leland_raw_halfwidth`) or
            clipping ratios outside :math:`0 \le r_{min} \le r_{max}`.
    """
    r_min = _require_finite(clip_min_ratio, "clip_min_ratio")
    r_max = float(clip_max_ratio)
    if math.isnan(r_max):
        raise ValueError("clip_max_ratio must not be NaN")
    if not 0.0 <= r_min <= r_max:
        raise ValueError("requires 0 <= clip_min_ratio <= clip_max_ratio")

    raw = leland_raw_halfwidth(w_target, friction, vol_relative, gamma)
    w = float(w_target)
    if raw == 0.0:
        return (w, w, 0.0)

    delta = min(max(raw, r_min * w), r_max * w)
    lower = max(0.0, w - delta)
    upper = min(1.0, w + delta)
    return (lower, upper, delta)
