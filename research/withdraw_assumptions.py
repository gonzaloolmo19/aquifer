"""What does ``aquifer.withdraw`` lose if its assumptions about the future are wrong?

Backs a table of ``docs/WITHDRAW.md``. The advice of the default assumptions is priced under
other ones, against the best sales for those. Random portfolios of three assets, the same as in
the tests; about 10 seconds::

    OMP_NUM_THREADS=1 PYTHONPATH=src:tests python research/withdraw_assumptions.py
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np
from test_withdraw import random_problem

from aquifer.withdraw import Assumptions, _solve

SEED, PORTFOLIOS = 5, 60
TRUTHS = {
    "growth 3 %": Assumptions(growth=0.03), "growth 9 %": Assumptions(growth=0.09),
    "later rate 19 %": Assumptions(later_rate=0.19), "later rate 27 %": Assumptions(later_rate=0.27),
    "2 years": Assumptions(years=2.0), "8 years": Assumptions(years=8.0),
    "25 years": Assumptions(years=25.0), "never sold": Assumptions(later_rate=0.0),
}


def losses(k: int) -> list[float]:
    p = random_problem(np.random.default_rng([SEED, k]))
    advice = _solve(p)
    out = [p.net]
    for truth in TRUTHS.values():
        q = replace(p, later=truth)
        out.append(q.cost(advice) - q.cost(_solve(q)))
    return out


def main() -> None:
    with ProcessPoolExecutor() as pool:
        table = np.array(list(pool.map(losses, range(PORTFOLIOS))))
    print(f"EUR lost by the default assumptions; mean cash raised {table[:, 0].mean():,.0f}")
    for i, name in enumerate(TRUTHS, 1):
        a = table[:, i]
        print(f"{name:16} mean {a.mean():6.0f}   95 % below {np.quantile(a, 0.95):6.0f}"
              f"   worst {a.max():6.0f}")


if __name__ == "__main__":
    main()
