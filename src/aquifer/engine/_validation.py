r"""Checks on the inputs, shared by the modules of the engine."""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = ["WEIGHT_SUM_TOL", "as_vector", "validate_inputs"]

FloatArray = NDArray[np.float64]

#: Slack allowed on the sum of a vector of weights (rounding errors).
WEIGHT_SUM_TOL: Final[float] = 1e-9


def as_vector(values: ArrayLike, name: str) -> FloatArray:
    """Convert to a non-empty, finite 1-D ``float64`` vector or raise ``ValueError``."""
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be a 1-D vector; got ndim={arr.ndim}")
    if arr.size == 0:
        raise ValueError(f"{name} must not be empty")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    return arr


def validate_inputs(
    weights_target: ArrayLike, current_values: ArrayLike, cash_inflow: float
) -> tuple[FloatArray, FloatArray, float]:
    """The three inputs of every decision, checked: target weights, values and new cash."""
    w = as_vector(weights_target, "weights_target")
    v = as_vector(current_values, "current_values")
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
