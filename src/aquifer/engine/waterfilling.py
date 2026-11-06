r"""Capital-injection allocation via *waterfilling* (KKT conditions).

Primal problem
--------------
Given target weights :math:`w^* \in \mathbb{R}^n_{\ge 0}`, current market values
:math:`W \in \mathbb{R}^n_{\ge 0}` and a cash inflow :math:`C \ge 0`, find the
injection :math:`u \in \mathbb{R}^n` (no sales allowed)

.. math::

    \min_{u}\ \tfrac12 \sum_{i=1}^{n} (u_i - D_i)^2
    \quad\text{s.t.}\quad \sum_{i=1}^{n} u_i = C,\qquad u_i \ge 0,

with deficits :math:`D_i = w_i^*(W_{tot} + C) - W_i` and
:math:`W_{tot} = \sum_i W_i`. This is exactly the Euclidean projection of
:math:`D` onto the scaled simplex :math:`\Delta_C = \{u \ge 0,\ 1^\top u = C\}`,
a strictly convex problem with a unique solution.

KKT conditions
--------------
With the Lagrangian
:math:`\mathcal{L} = \tfrac12\lVert u - D\rVert^2 - \nu(1^\top u - C) - \mu^\top u`,
:math:`\mu \ge 0`:

* stationarity:            :math:`u_i - D_i - \nu - \mu_i = 0`
* complementary slackness: :math:`\mu_i u_i = 0`

hence :math:`u_i = \max(0,\ D_i + \nu^*)`, where :math:`\nu^*` is the root of

.. math::

    \varphi(\nu) = \sum_{i} \max(0,\ D_i + \nu) - C .

:math:`\varphi` is continuous, piecewise linear and strictly increasing on
:math:`\{\varphi > -C\}`, so for :math:`C > 0` the root is unique.
Equivalently: :math:`D_i - u_i = -\nu^*` for every asset that receives capital
and :math:`D_i \le -\nu^*` for those that do not.

:math:`O(n \log n)` algorithm
-----------------------------
Sorting :math:`d_{(1)} \ge \dots \ge d_{(n)}` with :math:`S_k = \sum_{j\le k} d_{(j)}`:

.. math::

    \rho = \max\{k : d_{(k)} + (C - S_k)/k > 0\},\qquad
    \nu^* = (C - S_\rho)/\rho .

The condition always holds for :math:`k = 1` (it equals :math:`C > 0`) and the
set of indices satisfying it is a prefix, so :math:`\rho` exists and is found
with a vectorised cumulative sum. The sort dominates the cost.

Saturated regime
----------------
If :math:`\sum_i \max(0, D_i) \le C`, every positive deficit is filled and the
remainder :math:`R = C - \sum_i \max(0, D_i)` is distributed proportionally to
:math:`w^*` (specified business rule).

Note that :math:`\sum_i D_i = C\,(\sum_i w_i^*) - W_{tot}(1 - \sum_i w_i^*)`.
If :math:`\sum_i w_i^* = 1` then :math:`\sum_i D_i = C`, so
:math:`\sum_i \max(0, D_i) \ge C` with equality only when :math:`D \ge 0`: the
saturated regime reduces to :math:`u = D` with :math:`R = 0` and agrees with the
KKT solution (:math:`\nu^* = 0`). Only when :math:`\sum_i w_i^* < 1` (implicit
cash buffer) can :math:`R > 0` arise; in that case the proportional split is a
deliberate policy that departs from the optimum of the quadratic problem (which
would split :math:`R` evenly).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = [
    "WaterfillingSolution",
    "compute_deficits",
    "solve_waterfilling",
    "waterfill",
]

FloatArray = NDArray[np.float64]

#: Slack allowed on :math:`\sum w^* \le 1` (rounding errors in the weights).
WEIGHT_SUM_TOL: Final[float] = 1e-9


@dataclass(frozen=True, slots=True)
class WaterfillingSolution:
    r"""Full solution of the waterfilling problem.

    Attributes:
        allocation: Optimal injection :math:`u^*` (``shape (n,)``, :math:`u^* \ge 0`).
        deficits: Deficits :math:`D_i = w_i^*(W_{tot} + C) - W_i`.
        nu: Dual multiplier :math:`\nu^*` of the budget constraint. ``None``
            when the allocation was resolved by the saturated regime or when
            :math:`C = 0`.
        saturated: ``True`` if :math:`\sum_i \max(0, D_i) \le C`.
    """

    allocation: FloatArray
    deficits: FloatArray
    nu: float | None
    saturated: bool


def _as_vector(values: ArrayLike, name: str) -> FloatArray:
    """Convert to a non-empty, finite 1-D ``float64`` vector or raise ``ValueError``."""
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be a 1-D vector; got ndim={arr.ndim}")
    if arr.size == 0:
        raise ValueError(f"{name} must not be empty")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    return arr


def _validate(
    weights_target: ArrayLike, current_values: ArrayLike, cash_inflow: float
) -> tuple[FloatArray, FloatArray, float]:
    w = _as_vector(weights_target, "weights_target")
    v = _as_vector(current_values, "current_values")
    if w.shape != v.shape:
        raise ValueError(
            f"weights_target {w.shape} and current_values {v.shape} differ in shape"
        )
    if np.any(w < 0.0):
        raise ValueError("weights_target must be non-negative (long-only portfolio)")
    w_sum = math.fsum(w)
    if w_sum <= 0.0:
        raise ValueError("weights_target must have a strictly positive sum")
    if w_sum > 1.0 + WEIGHT_SUM_TOL:
        raise ValueError(f"sum(weights_target)={w_sum!r} exceeds 1")
    if np.any(v < 0.0):
        raise ValueError("current_values must be non-negative (no short positions)")
    c = float(cash_inflow)
    if not math.isfinite(c):
        raise ValueError("cash_inflow must be finite")
    if c < 0.0:
        raise ValueError("cash_inflow must be >= 0 (the engine does not sell)")
    return w, v, c


def compute_deficits(
    weights_target: FloatArray, current_values: FloatArray, cash_inflow: float
) -> FloatArray:
    r"""Deficits relative to the post-inflow target.

    .. math::  D_i = w_i^*\,(W_{tot} + C) - W_i,\qquad W_{tot} = \sum_j W_j .

    :math:`D_i > 0` means the asset is underweight (needs buying);
    :math:`D_i < 0` means it is overweight.
    """
    w_total = math.fsum(current_values)
    deficits: FloatArray = weights_target * (w_total + cash_inflow) - current_values
    return deficits


def _enforce_budget(u: FloatArray, cash_inflow: float) -> float:
    r"""Correct, *in place*, the rounding residual of :math:`\sum u_i - C`.

    1. The residual is spread evenly over the support :math:`\{u_i > 0\}`,
       which shifts :math:`\nu^*` uniformly and preserves stationarity
       (:math:`D_i - u_i` constant on the support).
    2. The rounding of those :math:`k` additions (up to :math:`k \cdot ulp/2`)
       is absorbed by the largest component, leaving a single final rounding
       :math:`\le ulp(\max u)/2`. Hence :math:`|\sum u - C| < 10^{-7}` holds for
       :math:`\max u \lesssim 9 \cdot 10^8`; beyond that, an absolute tolerance
       of :math:`10^{-7}` is below ``float64`` resolution.

    Returns:
        Uniform shift applied in step 1.
    """
    residual = cash_inflow - math.fsum(u)
    if residual == 0.0:
        return 0.0
    support = u > 0.0
    shift = residual / int(np.count_nonzero(support))
    u[support] += shift
    np.maximum(u, 0.0, out=u)
    leftover = cash_inflow - math.fsum(u)
    if leftover != 0.0:
        u[int(np.argmax(u))] += leftover
    return shift


def waterfill(
    weights_target: ArrayLike, current_values: ArrayLike, cash_inflow: float
) -> WaterfillingSolution:
    r"""Solve the waterfilling problem and return primal, deficits and dual.

    See the module documentation for the full KKT derivation.

    Args:
        weights_target: Target weights :math:`w^* \ge 0`, :math:`0 < \sum w^* \le 1`.
        current_values: Current market values :math:`W_i \ge 0`.
        cash_inflow: Cash inflow :math:`C \ge 0`.

    Returns:
        :class:`WaterfillingSolution` with :math:`u^*`, :math:`D`, :math:`\nu^*`
        and the saturated-regime flag.

    Raises:
        ValueError: Empty, non-finite, shape-mismatched or negative inputs, or
            :math:`\sum w^* \notin (0, 1]`.

    Complexity:
        :math:`O(n \log n)` time, :math:`O(n)` memory.
    """
    w, v, c = _validate(weights_target, current_values, cash_inflow)
    n = w.size

    deficits = compute_deficits(w, v, c)
    if c == 0.0:
        return WaterfillingSolution(np.zeros(n), deficits, None, saturated=False)

    positive_part = np.maximum(deficits, 0.0)
    covered = math.fsum(positive_part)

    if covered <= c:
        remainder = c - covered
        u = positive_part + remainder * (w / math.fsum(w))
        _enforce_budget(u, c)
        return WaterfillingSolution(u, deficits, None, saturated=True)

    # Active regime: exact search for ν* over the sorted deficits.
    d_sorted = np.sort(deficits)[::-1]
    prefix_sums = np.cumsum(d_sorted)
    ranks = np.arange(1, n + 1, dtype=np.float64)
    nu_candidates = (c - prefix_sums) / ranks
    rho = int(np.flatnonzero(d_sorted + nu_candidates > 0.0)[-1])
    nu = float(nu_candidates[rho])

    u = np.maximum(deficits + nu, 0.0)
    nu += _enforce_budget(u, c)
    return WaterfillingSolution(u, deficits, nu, saturated=False)


def solve_waterfilling(
    weights_target: np.ndarray, current_values: np.ndarray, cash_inflow: float
) -> np.ndarray:
    r"""Optimal no-sale capital injection via analytic waterfilling.

    Solves

    .. math::

        \min_{u}\ \tfrac12 \sum_i (u_i - D_i)^2
        \quad\text{s.t.}\quad \sum_i u_i = C,\ u_i \ge 0,
        \qquad D_i = w_i^*(W_{tot} + C) - W_i,

    through :math:`u_i = \max(0, D_i + \nu^*)` with the exact :math:`\nu^*`
    satisfying :math:`\sum_i \max(0, D_i + \nu^*) = C`. If
    :math:`\sum_i \max(0, D_i) \le C`, every deficit is filled and the remainder
    is split proportionally to :math:`w^*`. If :math:`C = 0`, returns the zero
    vector.

    Guaranteed invariants:
        * :math:`|\sum_i u_i - C| < 10^{-7}`
        * :math:`u_i \ge 0\ \forall i`

    Args:
        weights_target: Target weights :math:`w^*` (``shape (n,)``).
        current_values: Current values :math:`W` (``shape (n,)``).
        cash_inflow: Cash inflow :math:`C \ge 0`.

    Returns:
        ``float64`` vector :math:`u^*` of shape ``(n,)``.
    """
    return waterfill(weights_target, current_values, cash_inflow).allocation
