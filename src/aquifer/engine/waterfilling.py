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
    "solve_capped_waterfilling",
    "solve_grouped_waterfilling",
    "solve_waterfilling",
    "waterfill",
]

FloatArray = NDArray[np.float64]

#: Slack allowed on :math:`\sum w^* \le 1` (rounding errors in the weights).
WEIGHT_SUM_TOL: Final[float] = 1e-9

#: Relative slack allowed on :math:`\sum cap_i \ge B` in the capped solver.
CAPACITY_TOL: Final[float] = 1e-12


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


def _enforce_budget(
    u: FloatArray, cash_inflow: float, caps: FloatArray | None = None
) -> float:
    r"""Correct, *in place*, the rounding residual of :math:`\sum u_i - C`.

    1. The residual is spread evenly over the free components
       :math:`\{0 < u_i < cap_i\}`, which shifts :math:`\nu^*` uniformly and
       preserves stationarity (:math:`D_i - u_i` constant on that set).
    2. The rounding of those :math:`k` additions (up to :math:`k \cdot ulp/2`)
       is absorbed by the largest component that still has room in the needed
       direction, leaving a single final rounding :math:`\le ulp(\max u)/2`.
       Hence :math:`|\sum u - C| < 10^{-7}` holds for
       :math:`\max u \lesssim 9 \cdot 10^8`; beyond that, an absolute tolerance
       of :math:`10^{-7}` is below ``float64`` resolution.

    Args:
        u: Allocation to correct in place.
        cash_inflow: Target sum :math:`C`.
        caps: Optional upper bounds (``None`` means :math:`+\infty`).

    Returns:
        Uniform shift applied in step 1.
    """
    upper: FloatArray = np.full(u.shape, np.inf) if caps is None else caps
    residual = cash_inflow - math.fsum(u)
    if residual == 0.0:
        return 0.0
    free = (u > 0.0) & (u < upper)
    count = int(np.count_nonzero(free))
    shift = 0.0
    if count:
        shift = residual / count
        u[free] += shift
        np.clip(u, 0.0, upper, out=u)
    leftover = cash_inflow - math.fsum(u)
    if leftover != 0.0:
        room = upper - u if leftover > 0.0 else u
        eligible = room > 0.0
        if eligible.any():
            idx = int(np.argmax(np.where(eligible, u, -np.inf)))
            step = min(abs(leftover), float(room[idx]))
            u[idx] += math.copysign(step, leftover)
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


def solve_capped_waterfilling(
    deficits: ArrayLike, budget: float, caps: ArrayLike
) -> tuple[FloatArray, float]:
    r"""Waterfilling with per-component upper bounds (box-constrained simplex projection).

    Solves

    .. math::

        \min_{a}\ \tfrac12 \sum_i (a_i - D_i)^2
        \quad\text{s.t.}\quad \sum_i a_i = B,\qquad 0 \le a_i \le cap_i .

    KKT gives :math:`a_i = \operatorname{clip}(D_i + \nu^*,\ 0,\ cap_i)`, with
    :math:`\nu^*` the root of

    .. math::

        \varphi(\nu) = \sum_i \operatorname{clip}(D_i + \nu,\ 0,\ cap_i) - B .

    Each term is zero up to :math:`-D_i`, rises with slope 1 until
    :math:`cap_i - D_i` and is flat afterwards, so :math:`\varphi` is
    continuous, piecewise linear and non-decreasing. Its :math:`\le 2n`
    breakpoints are sorted, the value of :math:`\varphi` at each one follows
    from a cumulative sum of slope times gap, and :math:`\nu^*` is obtained by
    exact linear interpolation inside the crossing segment. Cost
    :math:`O(n \log n)`.

    Optimality conditions satisfied by the result:

    * :math:`D_i - a_i = -\nu^*` for free components :math:`0 < a_i < cap_i`;
    * :math:`D_i \le -\nu^*` where :math:`a_i = 0`;
    * :math:`D_i - cap_i \ge -\nu^*` where :math:`a_i = cap_i`.

    With all caps infinite this reduces to the uncapped waterfilling of
    :func:`waterfill`.

    Args:
        deficits: Unconstrained targets :math:`D` (``shape (n,)``).
        budget: Amount to distribute :math:`B \ge 0`.
        caps: Upper bounds :math:`cap_i \ge 0`; ``math.inf`` means uncapped.

    Returns:
        ``(allocation, nu)``. When :math:`B = 0`, ``nu`` is :math:`-\max D`;
        when the caps are exactly exhausted, ``nu`` is :math:`\max(cap - D)`.
        In both cases any smaller (resp. larger) value is also a valid dual.

    Raises:
        ValueError: Invalid shapes or values, :math:`B < 0`, or
            :math:`\sum cap_i < B` (infeasible).
    """
    d = _as_vector(deficits, "deficits")
    cap = np.asarray(caps, dtype=np.float64)
    if cap.shape != d.shape:
        raise ValueError(f"caps {cap.shape} and deficits {d.shape} differ in shape")
    if np.any(np.isnan(cap)) or np.any(cap < 0.0):
        raise ValueError("caps must be non-negative (math.inf allowed)")
    b = float(budget)
    if not math.isfinite(b) or b < 0.0:
        raise ValueError("budget must be finite and >= 0")

    n = d.size
    if b == 0.0:
        return np.zeros(n), float(-np.max(d))

    capacity = math.fsum(cap)
    if capacity <= b:
        if b - capacity > CAPACITY_TOL * max(1.0, b):
            raise ValueError(f"infeasible: sum(caps)={capacity!r} < budget={b!r}")
        return cap.copy(), float(np.max(cap - d))

    active = cap > 0.0
    starts = -d[active]
    ends = (cap - d)[active]
    finite_ends = ends[np.isfinite(ends)]
    points = np.concatenate((starts, finite_ends))
    slope_changes = np.concatenate((np.ones(starts.size), -np.ones(finite_ends.size)))
    order = np.argsort(points, kind="stable")
    points = points[order]
    slope_after = np.cumsum(slope_changes[order])  # slope on [p_k, p_{k+1})
    phi = np.concatenate(([0.0], np.cumsum(slope_after[:-1] * np.diff(points))))

    k = int(np.searchsorted(phi, b, side="left"))  # first breakpoint with φ >= B
    seg = k - 1  # φ(p_seg) < B <= φ(p_{seg+1}); seg >= 0 because φ(p_0) = 0 < B
    slope = float(slope_after[seg])
    # slope == 0 only if rounding put B just past φ's final plateau: saturate there.
    nu = float(points[seg]) + ((b - float(phi[seg])) / slope if slope > 0.0 else 0.0)

    a = np.clip(d + nu, 0.0, cap)
    nu += _enforce_budget(a, b, cap)
    return a, nu


IntArray = NDArray[np.int64]


def _group_index(group_ids: ArrayLike, n: int) -> tuple[IntArray, int]:
    """Validate dense group labels ``0..m-1`` and return them with ``m``."""
    g = np.asarray(group_ids)
    if g.shape != (n,):
        raise ValueError(f"group_ids must have shape ({n},)")
    if not np.issubdtype(g.dtype, np.integer):
        raise ValueError("group_ids must be integers")
    if n and (g.min() < 0):
        raise ValueError("group_ids must be dense labels 0..m-1")
    m = int(g.max()) + 1 if n else 0
    if np.unique(g).size != m:
        raise ValueError("group_ids must be dense labels 0..m-1 (no gaps)")
    return g.astype(np.int64), m


def solve_grouped_waterfilling(
    deficits: ArrayLike,
    budget: float,
    caps: ArrayLike,
    group_ids: ArrayLike,
    group_lower: ArrayLike | None = None,
    group_upper: ArrayLike | None = None,
) -> tuple[FloatArray, float, FloatArray]:
    r"""Capped waterfilling with lower/upper bounds on the total of each group.

    Solves

    .. math::

        \min_a\ \tfrac12 \sum_i (a_i - D_i)^2
        \quad\text{s.t.}\quad 0 \le a_i \le cap_i,\quad \sum_i a_i = B,\quad
        L_G \le \sum_{i \in G} a_i \le U_G .

    KKT. With a global multiplier :math:`\nu` for the budget and one multiplier
    per group bound, :math:`a_i = \operatorname{clip}(D_i + \nu_G, 0, cap_i)`, where:

    * :math:`\nu_G = \nu` if the group's bounds are inactive;
    * :math:`\nu_G \ge \nu` if the group sits at :math:`L_G` (it must absorb more
      than it would at the global level);
    * :math:`\nu_G \le \nu` if it sits at :math:`U_G`.

    Algorithm. Let :math:`\tau_G(\nu) = \sum_{i\in G}\operatorname{clip}(D_i+\nu,0,cap_i)`.
    The total :math:`F(\nu) = \sum_G \operatorname{clamp}(\tau_G(\nu), L_G, U_G)`
    is continuous, non-decreasing and piecewise linear. Its breakpoints are the
    members' :math:`-D_i` and :math:`cap_i - D_i`, plus each group's levels where
    :math:`\tau_G` reaches :math:`L_G` or :math:`U_G`. Those levels come from
    :func:`solve_capped_waterfilling`. :math:`F` is evaluated at the sorted
    breakpoints, :math:`O(n)` each and :math:`O(n^2)` overall, which is fine for
    portfolio sizes. :math:`\nu` is then found by exact linear interpolation.
    Groups whose bound is active are re-solved at that bound.

    With a single group and no bounds this is :func:`solve_capped_waterfilling`.

    Args:
        deficits: Unconstrained targets :math:`D` (``shape (n,)``).
        budget: Total to distribute :math:`B \ge 0`.
        caps: Per-component upper bounds :math:`cap_i \ge 0` (``math.inf`` allowed).
        group_ids: Dense integer labels ``0..m-1`` (``shape (n,)``).
        group_lower: :math:`L_G \ge 0` per group (default 0).
        group_upper: :math:`U_G \ge L_G` per group (default :math:`\infty`).

    Returns:
        ``(allocation, nu, group_nu)``: the allocation, the global level
        :math:`\nu` and the per-group levels :math:`\nu_G`.

    Raises:
        ValueError: Invalid inputs or an infeasible problem
            (:math:`\sum L_G > B`, :math:`L_G > \sum_{i\in G} cap_i`, or
            :math:`B > \sum_G \min(U_G, \sum_{i\in G} cap_i)`).
    """
    d = _as_vector(deficits, "deficits")
    n = d.size
    cap = np.asarray(caps, dtype=np.float64)
    if cap.shape != d.shape:
        raise ValueError("caps and deficits differ in shape")
    if np.any(np.isnan(cap)) or np.any(cap < 0.0):
        raise ValueError("caps must be non-negative (math.inf allowed)")
    b = float(budget)
    if not math.isfinite(b) or b < 0.0:
        raise ValueError("budget must be finite and >= 0")
    g, m = _group_index(group_ids, n)
    lower = (
        np.zeros(m)
        if group_lower is None
        else np.asarray(group_lower, dtype=np.float64)
    )
    upper = (
        np.full(m, np.inf)
        if group_upper is None
        else np.asarray(group_upper, dtype=np.float64)
    )
    if lower.shape != (m,) or upper.shape != (m,):
        raise ValueError(f"group bounds must have shape ({m},)")
    if not np.all(np.isfinite(lower)) or np.any(lower < 0.0) or np.any(np.isnan(upper)):
        raise ValueError(
            "group_lower must be finite and >= 0; group_upper must not be NaN"
        )
    if np.any(upper < lower):
        raise ValueError("group_upper must be >= group_lower")

    members = [np.flatnonzero(g == k) for k in range(m)]
    capacity = np.array([math.fsum(cap[idx]) for idx in members])
    hi = np.minimum(upper, capacity)
    tol = CAPACITY_TOL * max(1.0, b)
    if np.any(lower > capacity + tol):
        raise ValueError("infeasible: a group's lower bound exceeds its capacity")
    if math.fsum(lower) > b + tol or b > math.fsum(hi) + tol:
        raise ValueError(
            "infeasible: budget outside [sum(lower), sum(min(upper, capacity))]"
        )

    def total(nu: float) -> float:
        a = np.clip(d + nu, 0.0, cap)
        tau = np.array([math.fsum(a[idx]) for idx in members])
        return math.fsum(np.clip(tau, lower, hi))

    points = [-d, (cap - d)[np.isfinite(cap)]]
    for k, idx in enumerate(members):
        for bound in (lower[k], hi[k]):
            if math.isfinite(bound) and 0.0 < bound < capacity[k]:
                _, level = solve_capped_waterfilling(d[idx], bound, cap[idx])
                points.append(np.array([level]))
    bps = np.unique(np.concatenate(points))
    values = np.array([total(float(x)) for x in bps])

    k = int(np.searchsorted(values, b, side="left"))
    if k == 0:
        nu = float(bps[0])
    elif k < bps.size:
        x0, x1, f0, f1 = (
            float(bps[k - 1]),
            float(bps[k]),
            float(values[k - 1]),
            float(values[k]),
        )
        nu = x0 + (b - f0) * (x1 - x0) / (f1 - f0) if f1 > f0 else x1
    else:  # beyond the last breakpoint: only infinite caps keep F rising
        x0, f0 = float(bps[-1]), float(values[-1])
        slope = total(x0 + 1.0) - f0
        nu = x0 + (b - f0) / slope if slope > 0.0 else x0

    a = np.clip(d + nu, 0.0, cap)
    group_nu = np.full(m, nu)
    free = np.ones(n, dtype=bool)
    fixed_total = 0.0
    for k, idx in enumerate(members):
        tau = math.fsum(a[idx])
        scale = CAPACITY_TOL * max(
            1.0, abs(lower[k]), abs(hi[k]) if math.isfinite(hi[k]) else 1.0
        )
        target = None
        if tau < lower[k] - scale:
            target = float(lower[k])
        elif tau > hi[k] + scale:
            target = float(hi[k])
        if target is not None:
            a_k, nu_k = solve_capped_waterfilling(d[idx], target, cap[idx])
            a[idx] = a_k
            group_nu[k] = nu_k
            free[idx] = False
            fixed_total += target
    if free.any():
        a_free = a[free]
        _enforce_budget(a_free, b - fixed_total, cap[free])
        a[free] = a_free
    return a, nu, group_nu
