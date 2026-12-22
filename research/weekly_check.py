r"""Does it pay to move money between contributions? Backs R12 in ``docs/KNOWN_ISSUES.md``.

The weekly check runs the engine with no new cash, so it can advise a transfer days before a
contribution that would have corrected the drift for free. This compares, in weekly steps:

* ``weekly``: the engine every week, with the contribution every fourth week (today's rule);
* ``wait``: transfers only together with the contribution;
* ``look ahead``: every week, but a transfer is made only if the engine would still advise one
  after adding the next contribution now.

Same model, objective and units as ``simulate_policies.py``. Under two minutes on 16 cores::

    PYTHONPATH=src python research/weekly_check.py
"""

from __future__ import annotations

import math
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from simulate_policies import CORR, MEAN, VOL, V, W, WEALTH, FloatArray, Scenario

from aquifer.engine.rebalance import RebalanceConfig, plan_rebalance

PATHS, YEARS, WEEKS, SEED = 150, 8, 52, 2
RULES = ("weekly", "wait", "look ahead")
INFLOWS = (0.0025, 0.005, 0.01)
SCENARIOS = {
    "base": (Scenario(), 0.0),
    "fixed cost 2 EUR": (Scenario(), 2.0),
    "aversion 5": (Scenario(aversion=5.0), 0.0),
    "cost 0.3 %": (Scenario(cost=0.003), 0.0),
}


def losses(scenario: Scenario, fixed_cost: float, inflow: float, rule: str) -> tuple[FloatArray,
                                                                                     float]:
    """Loss of each path in bp/yr, and transfers per year. Shocks are common to all rules."""
    rng = np.random.default_rng(SEED)
    shocks = rng.standard_normal((PATHS, YEARS * WEEKS, W.size)) @ np.linalg.cholesky(CORR).T
    growth = np.exp((MEAN - VOL**2 / 2.0) / WEEKS + shocks * VOL / math.sqrt(WEEKS))
    costs = np.full(W.size, scenario.cost)
    cfg = RebalanceConfig(allow_sales=True, tracking_aversion=scenario.aversion,
                          fixed_cost=fixed_cost)
    out, events = np.zeros(PATHS), 0
    for i in range(PATHS):
        p = W.copy()
        variance = sales = 0.0
        for week in range(YEARS * WEEKS):
            q = p * growth[i, week]
            q /= q.sum()
            due = week % 4 == 3
            c = inflow if due else 0.0
            q = q * (1.0 - c)
            act = due or rule == "weekly"
            if rule == "look ahead" and not due:
                ahead = plan_rebalance(W, q * WEALTH, inflow * WEALTH, costs, cfg)
                act = bool(np.any(ahead.final_values < q * WEALTH - 1e-6 * WEALTH))
            p = plan_rebalance(W, q * WEALTH, c * WEALTH, costs, cfg).final_values / WEALTH if (
                act) else q
            if week >= WEEKS:
                gap = p - W
                variance += float(gap @ V @ gap)
                sold = float(np.maximum(q - p, 0.0).sum())
                if sold > 1e-6:
                    sales += sold
                    events += 1
        years = YEARS - 1
        out[i] = 1e4 * (scenario.aversion * variance / (years * WEEKS)
                        + 2.0 * scenario.cost * sales / years)
    return out, events / (PATHS * (YEARS - 1))


def _job(args: tuple[str, float, str]) -> tuple[tuple[str, float, str], tuple[FloatArray, float]]:
    scenario, fixed_cost = SCENARIOS[args[0]]
    return args, losses(scenario, fixed_cost, args[1], args[2])


def main() -> None:
    jobs = [(s, c, r) for s in SCENARIOS for c in INFLOWS for r in RULES]
    with ProcessPoolExecutor() as pool:
        done = dict(pool.map(_job, jobs))
    print("loss in bp/yr (transfers per year); difference from `weekly` +- standard error")
    for s in SCENARIOS:
        for c in INFLOWS:
            base, _ = done[s, c, "weekly"]
            cells = []
            for r in RULES:
                loss, events = done[s, c, r]
                diff = loss - base
                error = diff.std(ddof=1) / math.sqrt(PATHS)
                cells.append(f"{r}: {loss.mean():.3f} ({events:.2f}) {diff.mean():+.3f}+-{error:.3f}")
            print(f"{s:18} inflow {c:.2%}/4 wk   " + "   ".join(cells))


if __name__ == "__main__":
    main()
