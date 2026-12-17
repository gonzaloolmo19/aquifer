r"""Monte Carlo comparison of contribution and rebalancing policies.

Backs the numbers quoted in ``docs/RESEARCH.md``. Needs only numpy and aquifer::

    PYTHONPATH=src python research/simulate_policies.py

Every policy is scored with the objective the engine itself minimises (Leland's):

    loss = lambda * (x - w)' V (x - w)  +  2 k * (sales per year)

in basis points of wealth per year. The first term is the certainty-equivalent price of
the tracking error, not money lost; the second is the round-trip cost of the transfers.
The cost of investing the contribution is the same for every policy and is left out.

Model: monthly steps, lognormal i.i.d. returns, a contribution equal to a constant
fraction of wealth, 11 years starting on target, first year discarded. It assumes that
the target is right, and it has no momentum, mean reversion or volatility clustering.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from aquifer.engine.rebalance import RebalanceConfig, plan_rebalance

FloatArray = NDArray[np.float64]
Policy = Callable[[FloatArray, float, int], FloatArray]

# World equity, emerging markets, small caps, global bonds. Assumed round numbers.
W = np.array([0.5, 0.1, 0.1, 0.3])
VOL = np.array([0.16, 0.20, 0.20, 0.05])
CORR = np.array(
    [[1.0, 0.75, 0.85, 0.1], [0.75, 1.0, 0.7, 0.1], [0.85, 0.7, 1.0, 0.1], [0.1, 0.1, 0.1, 1.0]]
)
MEAN = np.array([0.07, 0.07, 0.075, 0.025])
V = np.outer(VOL, VOL) * CORR

WEALTH = 100_000.0
INFLOWS = (0.0, 0.0025, 0.005, 0.01)
PATHS, MONTHS, BURN_IN, SEED = 300, 132, 12, 1


@dataclass(frozen=True)
class Scenario:
    """Tracking aversion, one-way cost and degrees of freedom of the return shocks."""

    aversion: float = 1.5
    cost: float = 0.001
    tail_df: int | None = None


def growth_paths(scenario: Scenario) -> FloatArray:
    rng = np.random.default_rng(SEED)
    z = rng.standard_normal((PATHS, MONTHS, W.size))
    if scenario.tail_df is not None:
        df = scenario.tail_df
        z *= np.sqrt((df - 2) / rng.chisquare(df, (PATHS, MONTHS, 1)))
    shocks = (z @ np.linalg.cholesky(CORR).T) * VOL / math.sqrt(12.0)
    growth: FloatArray = np.exp((MEAN - VOL**2 / 2.0) / 12.0 + shocks)
    return growth


def engine(
    scenario: Scenario, width: float = 1.0, fixed_cost: float = 0.0, every: int = 1,
    sales: bool = True,
) -> Policy:
    """The aquifer engine. ``width`` scales its bands (they go with aversion^(-1/3))."""
    costs = np.full(W.size, scenario.cost)
    on, off = (
        RebalanceConfig(
            allow_sales=allow, tracking_aversion=scenario.aversion / width**3, fixed_cost=fixed_cost
        )
        for allow in (sales, False)
    )

    def step(q: FloatArray, c: float, month: int) -> FloatArray:
        cfg = on if (month + 1) % every == 0 else off
        rows = [plan_rebalance(W, r * WEALTH, c * WEALTH, costs, cfg).final_values for r in q]
        out: FloatArray = np.array(rows) / WEALTH
        return out

    return step


def proportional(q: FloatArray, c: float, month: int) -> FloatArray:
    """Split the contribution by target weight and never sell."""
    out: FloatArray = q + c * W
    return out


def single_purchase(q: FloatArray, c: float, month: int) -> FloatArray:
    """Put the whole contribution in the most underweight asset and never sell."""
    x = q.copy()
    x[np.arange(len(q)), np.argmax(W - q, axis=1)] += c
    return x


def relative_gaps(q: FloatArray, c: float, month: int) -> FloatArray:
    """Waterfilling on gaps relative to each target (Mao's lazy rebalancing), no sales."""
    ratio = q / W
    order = np.argsort(ratio, axis=1)
    held = np.cumsum(np.take_along_axis(q, order, axis=1), axis=1)
    level = (c + held) / np.cumsum(W[order], axis=1)
    reached = level > np.take_along_axis(ratio, order, axis=1)
    last = np.where(reached, np.arange(1, W.size + 1), 0).max(axis=1) - 1
    top = level[np.arange(len(q)), np.maximum(last, 0)][:, None]
    out: FloatArray = q + np.maximum(top * W - q, 0.0) if c > 0.0 else q
    return out


def back_to_target(scenario: Scenario, every: int = 1, threshold: float = 0.0) -> Policy:
    """Waterfill, then return to target every ``every`` months or past ``threshold``."""
    fill = engine(scenario, sales=False)

    def step(q: FloatArray, c: float, month: int) -> FloatArray:
        x = fill(q, c, month)
        due = (month + 1) % every == 0
        reset = due & (np.abs(x - W).max(axis=1) >= threshold)
        x[reset] = W
        return x

    return step


def covariance_aware(scenario: Scenario, horizon: float) -> Policy:
    r"""Single-period QP of Dybvig & Pezzo (2019), solved by ADMM for all paths at once.

    min lambda (x-w)'V(x-w) + (2k/horizon) sum (q-x)^+  s.t. sum x = 1, x >= 0.
    ``horizon`` (years) is how long a trade is assumed to last; it is tuned, not derived.
    """
    lam, price = scenario.aversion, 2.0 * scenario.cost / horizon
    rho = 2.0 * lam * float(np.diag(V).mean())
    inv = np.linalg.inv(2.0 * lam * V + rho * np.eye(W.size))
    ones, pull = inv.sum(axis=1), 2.0 * lam * V @ W

    def step(q: FloatArray, c: float, month: int) -> FloatArray:
        z, u = q.copy(), np.zeros_like(q)
        for _ in range(400):
            b = (pull + rho * (z - u)) @ inv
            x = b - np.outer((b.sum(axis=1) - 1.0) / ones.sum(), ones)
            a = x + u
            sold = np.minimum(a + price / rho, q)
            z = np.maximum(np.where(a >= q, a, sold), 0.0)
            u += x - z
        out: FloatArray = z / z.sum(axis=1, keepdims=True)
        return out

    return step


def score(policy: Policy, scenario: Scenario, inflow: float) -> tuple[float, float, float]:
    """``(loss in bp/yr, tracking error in %, months per year with a transfer)``."""
    growth = growth_paths(scenario)
    p = np.tile(W, (PATHS, 1))
    variance = sales = events = 0.0
    for month in range(MONTHS):
        before = p * growth[:, month]
        before /= before.sum(axis=1, keepdims=True)
        q = before * (1.0 - inflow)
        p = policy(q, inflow, month)
        if month >= BURN_IN:
            for gap in (p - W, before - W):
                variance += 0.5 * float(np.einsum("ij,jk,ik->i", gap, V, gap).mean())
            sold = np.maximum(q - p, 0.0)
            sold[sold < 1e-6] = 0.0
            sales += float(sold.sum(axis=1).mean())
            events += float((sold.sum(axis=1) > 0.0).mean())
    months = MONTHS - BURN_IN
    variance /= months
    per_year = 12.0 / months
    loss = scenario.aversion * variance + 2.0 * scenario.cost * sales * per_year
    return loss * 1e4, math.sqrt(variance) * 100.0, events * per_year


def policies(s: Scenario) -> dict[str, Policy]:
    out: dict[str, Policy] = {
        "contribute by target weight, no sales": proportional,
        "one purchase, most underweight": single_purchase,
        "waterfilling, no sales": engine(s, sales=False),
        "waterfilling on relative gaps, no sales": relative_gaps,
        "waterfilling + monthly to target": back_to_target(s),
        "waterfilling + yearly to target": back_to_target(s, every=12),
        "waterfilling + 5-point threshold": back_to_target(s, threshold=0.05),
    }
    for width in (0.5, 0.7, 1.0, 1.2, 1.5, 2.0):
        out[f"engine, bands x{width}"] = engine(s, width=width)
    for every in (3, 12):
        out[f"engine, sales allowed every {every} months"] = engine(s, every=every)
    for fixed in (1.0, 5.0, 20.0):
        out[f"engine, fixed cost {fixed:.0f} EUR"] = engine(s, fixed_cost=fixed)
    for horizon in (0.5, 2.0 / 3.0, 1.0, 2.0):
        out[f"covariance-aware QP, horizon {horizon:.2f} y"] = covariance_aware(s, horizon)
    return out


SCENARIOS = {
    "base": Scenario(),
    "fat tails (t, 4 df)": Scenario(tail_df=4),
    "aversion 5": Scenario(aversion=5.0),
    "cost 0.3 %": Scenario(cost=0.003),
}


def _job(args: tuple[str, str, float]) -> tuple[tuple[str, str, float], tuple[float, float, float]]:
    scenario = SCENARIOS[args[0]]
    return args, score(policies(scenario)[args[1]], scenario, args[2])


def main() -> None:
    names = list(policies(Scenario()))
    jobs = [(s, name, c) for s in SCENARIOS for name in names for c in INFLOWS]
    with ProcessPoolExecutor() as pool:
        results = dict(pool.map(_job, jobs))
    print("cells: loss bp/yr (tracking error %, months per year with a transfer)")
    for s in SCENARIOS:
        print(f"\n== {s}\n{'monthly inflow / wealth':42}" + "".join(f"{c:>20.2%}" for c in INFLOWS))
        for name in names:
            cells = (results[s, name, c] for c in INFLOWS)
            print(f"{name:42}" + "".join(f"{a:8.2f} ({b:4.2f},{e:5.2f})" for a, b, e in cells))


if __name__ == "__main__":
    main()
