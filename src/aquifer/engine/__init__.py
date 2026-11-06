"""Phase 1: deterministic mathematical core (no I/O)."""

from aquifer.engine.leland import calculate_leland_band, leland_raw_halfwidth
from aquifer.engine.waterfilling import (
    WaterfillingSolution,
    compute_deficits,
    solve_waterfilling,
    waterfill,
)

__all__ = [
    "WaterfillingSolution",
    "calculate_leland_band",
    "compute_deficits",
    "leland_raw_halfwidth",
    "solve_waterfilling",
    "waterfill",
]
