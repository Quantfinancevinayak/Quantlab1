"""Block-bootstrap Monte Carlo projections from realized portfolio returns."""

from __future__ import annotations

import math

import numpy as np


def block_bootstrap_projection(
    returns: list[float],
    starting_value: float,
    *,
    simulations: int = 5000,
    horizon_days: int = 1260,
    block_length: int = 20,
    seed: int | None = None,
) -> dict:
    """Resample contiguous historical return blocks and summarize projected paths.

    Returns already include the original strategy's trading costs. Circular blocks
    retain short-term ordering while allowing every historical date to be sampled.
    """
    history = np.asarray(returns, dtype=np.float64)
    if history.ndim != 1 or history.size < 2 or not np.isfinite(history).all():
        raise ValueError("At least two finite daily portfolio returns are required")
    if np.any(history < -1):
        raise ValueError("Daily portfolio returns below -100% cannot be compounded")
    if not math.isfinite(starting_value) or starting_value <= 0:
        raise ValueError("Starting portfolio value must be finite and greater than zero")
    if not 100 <= simulations <= 5000:
        raise ValueError("simulations must be between 100 and 5000")
    if not 20 <= horizon_days <= 2520:
        raise ValueError("horizon_days must be between 20 and 2520")
    if not 2 <= block_length <= min(252, history.size):
        raise ValueError("block_length must be between 2 and the smaller of 252 or the history length")

    rng = np.random.default_rng(seed)
    blocks_per_path = (horizon_days + block_length - 1) // block_length
    offsets = np.arange(block_length, dtype=np.int32)
    path_values = np.empty((simulations, horizon_days), dtype=np.float64)
    max_drawdowns = np.empty(simulations, dtype=np.float64)
    batch_size = 256

    for first in range(0, simulations, batch_size):
        count = min(batch_size, simulations - first)
        starts = rng.integers(0, history.size, size=(count, blocks_per_path))
        indices = (starts[:, :, None] + offsets[None, None, :]) % history.size
        sampled = history[indices.reshape(count, -1)[:, :horizon_days]]
        wealth = starting_value * np.cumprod(1.0 + sampled, axis=1)
        if not np.isfinite(wealth).all():
            raise ValueError("Projected portfolio values overflowed; reduce the horizon or review extreme returns")
        path_values[first:first + count] = wealth
        peaks = np.maximum.accumulate(np.concatenate((
            np.full((count, 1), starting_value), wealth,
        ), axis=1), axis=1)[:, 1:]
        drawdowns = wealth / peaks - 1.0
        max_drawdowns[first:first + count] = np.min(drawdowns, axis=1)

    probabilities = (5, 25, 50, 75, 95)
    fan = np.percentile(path_values, probabilities, axis=0)
    terminal = path_values[:, -1]
    dd_percentiles = np.percentile(max_drawdowns, probabilities)
    return {
        "method": "circular_block_bootstrap",
        "simulations": simulations,
        "horizon_days": horizon_days,
        "block_length": block_length,
        "history_observations": int(history.size),
        "starting_value": float(starting_value),
        "seed": seed,
        "probability_of_loss": float(np.mean(terminal < starting_value)),
        "terminal_value_percentiles": {
            f"p{percentile}": float(value)
            for percentile, value in zip(probabilities, np.percentile(terminal, probabilities))
        },
        "maximum_drawdown_percentiles": {
            f"p{percentile}": float(value)
            for percentile, value in zip(probabilities, dd_percentiles)
        },
        "fan": [
            {"day": day + 1, **{
                f"p{percentile}": float(fan[index, day])
                for index, percentile in enumerate(probabilities)
            }}
            for day in range(horizon_days)
        ],
    }
