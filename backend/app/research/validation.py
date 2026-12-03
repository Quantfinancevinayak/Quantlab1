"""Chronological validation and multiple-testing diagnostics for daily returns."""

from dataclasses import dataclass
from itertools import combinations
import math
from statistics import NormalDist

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class ValidationSplit:
    train: np.ndarray
    test: np.ndarray
    test_groups: tuple[int, ...] = ()


def summarize_returns(returns, annualization: int = 252) -> dict:
    values = np.asarray(returns, dtype=float)
    values = values[np.isfinite(values)]
    if not len(values):
        return {"observations": 0, "total_return": None, "sharpe": None, "volatility": None, "max_drawdown": None}
    equity = np.cumprod(1 + values)
    volatility = float(np.std(values, ddof=1) * math.sqrt(annualization)) if len(values) > 1 else None
    std = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
    sharpe = float(np.mean(values) / std * math.sqrt(annualization)) if std > 0 else None
    peak = np.maximum.accumulate(np.r_[1.0, equity])[1:]
    drawdown = equity / peak - 1
    return {
        "observations": int(len(values)),
        "total_return": float(equity[-1] - 1),
        "sharpe": sharpe,
        "volatility": volatility,
        "max_drawdown": float(np.min(drawdown)),
    }


def walk_forward_splits(
    n_samples: int,
    train_size: int,
    test_size: int,
    step_size: int | None = None,
    gap: int = 0,
    expanding: bool = True,
) -> list[ValidationSplit]:
    """Create expanding or rolling chronological folds; never shuffle observations."""
    if n_samples < 1 or train_size < 1 or test_size < 1 or gap < 0:
        raise ValueError("Sample, train, and test sizes must be positive; gap cannot be negative")
    step = step_size or test_size
    if step < 1:
        raise ValueError("step_size must be positive")
    if step < test_size:
        raise ValueError("step_size cannot be smaller than test_size because OOS folds would overlap")
    splits = []
    train_end = train_size
    while train_end + gap + test_size <= n_samples:
        train_start = 0 if expanding else train_end - train_size
        test_start = train_end + gap
        splits.append(
            ValidationSplit(
                np.arange(train_start, train_end),
                np.arange(test_start, test_start + test_size),
            )
        )
        train_end += step
    if not splits:
        raise ValueError("No walk-forward folds fit; reduce train/test sizes or gap")
    return splits


def time_series_splits(
    n_samples: int, n_splits: int = 5, test_size: int | None = None,
    gap: int = 0, max_train_size: int | None = None,
) -> list[ValidationSplit]:
    if n_splits < 2 or gap < 0:
        raise ValueError("n_splits must be at least 2 and gap cannot be negative")
    size = test_size or n_samples // (n_splits + 1)
    if size < 1:
        raise ValueError("test_size is too small for the sample count")
    first_test = n_samples - n_splits * size
    if first_test <= gap:
        raise ValueError("Not enough observations for the requested folds and gap")
    result = []
    for fold in range(n_splits):
        test_start = first_test + fold * size
        train_end = test_start - gap
        train_start = max(0, train_end - max_train_size) if max_train_size else 0
        result.append(
            ValidationSplit(
                np.arange(train_start, train_end),
                np.arange(test_start, test_start + size),
            )
        )
    return result


def _label_intervals(n_samples: int, label_start=None, label_end=None) -> tuple[np.ndarray, np.ndarray]:
    starts = np.arange(n_samples) if label_start is None else np.asarray(label_start, dtype=int)
    ends = np.arange(n_samples) if label_end is None else np.asarray(label_end, dtype=int)
    if len(starts) != n_samples or len(ends) != n_samples:
        raise ValueError("Label interval arrays must match n_samples")
    if np.any(starts < 0) or np.any(ends >= n_samples) or np.any(starts > ends):
        raise ValueError("Each label interval must be a valid inclusive index range")
    return starts, ends


def _purge_train(
    train: np.ndarray,
    test: np.ndarray,
    starts: np.ndarray,
    ends: np.ndarray,
    embargo: int,
    test_groups: list[np.ndarray] | None = None,
) -> np.ndarray:
    keep = np.ones(len(train), dtype=bool)
    segments = test_groups or [test]
    for group in segments:
        if not len(group):
            continue
        test_start = int(starts[group].min())
        test_end = int(ends[group].max())
        overlaps = (starts[train] <= test_end) & (ends[train] >= test_start)
        embargoed = (train > test_end) & (train <= test_end + embargo)
        keep &= ~(overlaps | embargoed)
    return train[keep]


def purged_kfold_splits(
    n_samples: int,
    n_splits: int = 5,
    label_start=None,
    label_end=None,
    embargo: int = 0,
) -> list[ValidationSplit]:
    if n_splits < 2 or n_splits > n_samples or embargo < 0:
        raise ValueError("Invalid split count or embargo")
    starts, ends = _label_intervals(n_samples, label_start, label_end)
    folds = np.array_split(np.arange(n_samples), n_splits)
    result = []
    all_indices = np.arange(n_samples)
    for test in folds:
        mask = np.ones(n_samples, dtype=bool)
        mask[test] = False
        train = _purge_train(all_indices[mask], test, starts, ends, embargo)
        result.append(ValidationSplit(train, test))
    return result


def _parallel_classes(n_groups: int, test_groups: int) -> list[tuple[tuple[int, ...], ...]]:
    groups = tuple(range(n_groups))
    classes = []

    def build(remaining: tuple[int, ...], chosen: tuple[tuple[int, ...], ...]) -> None:
        if not remaining:
            classes.append(tuple(sorted(chosen)))
            return
        first = remaining[0]
        for block in combinations(remaining[1:], test_groups - 1):
            part = (first, *block)
            part_set = set(part)
            rest = tuple(item for item in remaining if item not in part_set)
            build(rest, chosen + (part,))

    build(groups, ())
    return classes


def cpcv_path_groups(n_groups: int, test_groups: int) -> list[list[tuple[int, ...]]]:
    """Partition all test-group combinations into complete OOS paths.

    Exact path reconstruction requires test_groups to divide n_groups. Small group
    counts are intentional: the number of combinations grows rapidly.
    """
    if n_groups < 2 or test_groups < 1 or test_groups >= n_groups or n_groups % test_groups:
        raise ValueError("CPCV path reconstruction requires 0 < test_groups < n_groups and exact divisibility")
    if n_groups > 10:
        raise ValueError("CPCV path reconstruction is limited to at most 10 groups")
    all_splits = set(combinations(range(n_groups), test_groups))
    parallel = _parallel_classes(n_groups, test_groups)
    by_split = {split: [] for split in all_splits}
    for path in parallel:
        for split in path:
            by_split[split].append(frozenset(path))

    memo: set[frozenset] = set()

    def cover(uncovered: frozenset) -> list[list[tuple[int, ...]]] | None:
        if not uncovered:
            return []
        if uncovered in memo:
            return None
        memo.add(uncovered)
        first = min(uncovered)
        for path in by_split[first]:
            if path.issubset(uncovered):
                rest = cover(uncovered - path)
                if rest is not None:
                    return [sorted(path)] + rest
        return None

    paths = cover(frozenset(all_splits))
    if paths is None:
        raise ValueError("Could not decompose CPCV splits into complete paths for this configuration")
    return paths


def purged_cpcv_splits(
    n_samples: int,
    n_groups: int = 6,
    n_test_groups: int = 2,
    label_start=None,
    label_end=None,
    embargo: int = 0,
) -> list[ValidationSplit]:
    if n_groups > n_samples or embargo < 0:
        raise ValueError("Invalid CPCV group count or embargo")
    cpcv_path_groups(n_groups, n_test_groups)  # Validate reconstructable path configuration.
    starts, ends = _label_intervals(n_samples, label_start, label_end)
    groups = [group for group in np.array_split(np.arange(n_samples), n_groups) if len(group)]
    result = []
    all_indices = np.arange(n_samples)
    for test_group_ids in combinations(range(n_groups), n_test_groups):
        test_groups = [groups[group_id] for group_id in test_group_ids]
        test = np.concatenate(test_groups)
        mask = np.ones(n_samples, dtype=bool)
        mask[test] = False
        train = _purge_train(all_indices[mask], test, starts, ends, embargo, test_groups)
        result.append(ValidationSplit(train, test, tuple(test_group_ids)))
    return result


def walk_forward_select(
    returns: pd.DataFrame,
    train_size: int,
    test_size: int,
    step_size: int | None = None,
    objective: str = "sharpe",
    expanding: bool = True,
    gap: int = 0,
) -> dict:
    """Select among fixed candidate return streams using train data only."""
    if returns.empty or returns.isna().any().any():
        raise ValueError("Candidate return matrix must be non-empty and complete on common dates")
    if objective not in {"sharpe", "total_return"}:
        raise ValueError("objective must be sharpe or total_return")
    if not returns.index.is_monotonic_increasing or not returns.index.is_unique:
        raise ValueError("Return dates must be unique and chronological")
    folds = walk_forward_splits(len(returns), train_size, test_size, step_size, gap=gap, expanding=expanding)
    oos_parts = []
    fold_results = []
    for fold_no, split in enumerate(folds, start=1):
        train = returns.iloc[split.train]
        scores = {
            name: summarize_returns(train[name])[objective]
            for name in returns.columns
        }
        valid_scores = {name: score for name, score in scores.items() if score is not None and np.isfinite(score)}
        if not valid_scores:
            raise ValueError(f"No valid training score in walk-forward fold {fold_no}")
        selected = max(sorted(valid_scores), key=lambda name: valid_scores[name])
        test = returns.iloc[split.test][selected]
        oos_parts.append(test)
        fold_results.append({
            "fold": fold_no,
            "train_start": str(returns.index[split.train[0]]),
            "train_end": str(returns.index[split.train[-1]]),
            "test_start": str(returns.index[split.test[0]]),
            "test_end": str(returns.index[split.test[-1]]),
            "selected_candidate": str(selected),
            "training_scores": {str(k): float(v) if v is not None else None for k, v in scores.items()},
            "oos_metrics": summarize_returns(test),
        })
    combined = pd.concat(oos_parts).sort_index()
    return {
        "objective": objective,
        "folds": fold_results,
        "combined_oos": {
            "dates": [str(day) for day in combined.index],
            "returns": [float(value) for value in combined],
            "metrics": summarize_returns(combined),
        },
        "interpretation": (
            "Candidate selection used each training window only. Inputs are saved full-period "
            "candidate return streams; strategy switching liquidation costs and position resets "
            "are not simulated by this diagnostic."
        ),
    }


def probability_of_backtest_overfitting(block_scores: pd.DataFrame) -> dict:
    """CSCV PBO from strategy-by-block performance scores; score columns are time blocks."""
    if block_scores.shape[0] < 2 or block_scores.shape[1] < 4 or block_scores.shape[1] % 2:
        raise ValueError("PBO requires at least two strategies and an even count of four or more time blocks")
    values = block_scores.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("PBO score matrix must be finite and rectangular")
    n_strategies, n_blocks = values.shape
    half = n_blocks // 2
    lambdas = []
    selected = []
    # Keep one member of each symmetric IS/OOS partition by fixing block zero in IS.
    for is_blocks in combinations(range(n_blocks), half):
        if 0 not in is_blocks:
            continue
        oos_blocks = tuple(block for block in range(n_blocks) if block not in is_blocks)
        in_scores = values[:, is_blocks].mean(axis=1)
        out_scores = values[:, oos_blocks].mean(axis=1)
        winner = int(np.argmax(in_scores))
        ascending_rank = float(pd.Series(out_scores).rank(method="average", ascending=True).iloc[winner])
        omega = ascending_rank / (n_strategies + 1)
        lambdas.append(math.log(omega / (1 - omega)))
        selected.append({
            "in_sample_blocks": list(is_blocks),
            "out_of_sample_blocks": list(oos_blocks),
            "in_sample_winner": str(block_scores.index[winner]),
            "selected_oos_rank": ascending_rank,
            "selected_oos_percentile": omega,
        })
    return {
        "pbo": float(np.mean(np.asarray(lambdas) <= 0)),
        "partitions": selected,
        "logit_oos_ranks": lambdas,
        "strategy_trials": int(n_strategies),
        "interpretation": "PBO is the fraction of symmetric splits where the in-sample winner ranks below the OOS median.",
    }


def deflated_sharpe_ratio(returns, trials: int = 1, annualization: int = 252) -> dict:
    """Return probabilistic DSR using a null expected-maximum Sharpe for multiple trials."""
    values = np.asarray(returns, dtype=float)
    values = values[np.isfinite(values)]
    if trials < 1 or len(values) < 3:
        raise ValueError("DSR needs at least three finite returns and one or more trials")
    mean = float(values.mean())
    std = float(values.std(ddof=1))
    if std == 0:
        return {"observations": int(len(values)), "trials": trials, "sharpe": None, "dsr": None}
    sr = mean / std
    centered = values - mean
    m2 = float(np.mean(centered**2))
    skew = float(np.mean(centered**3) / m2**1.5) if m2 > 0 else 0.0
    raw_kurtosis = float(np.mean(centered**4) / m2**2) if m2 > 0 else 3.0
    sigma_null = 1 / math.sqrt(len(values) - 1)
    if trials == 1:
        expected_max_sr = 0.0
    else:
        normal = NormalDist()
        euler_gamma = 0.5772156649015329
        expected_max_sr = sigma_null * (
            (1 - euler_gamma) * normal.inv_cdf(1 - 1 / trials)
            + euler_gamma * normal.inv_cdf(1 - 1 / (trials * math.e))
        )
    variance = 1 - skew * sr + ((raw_kurtosis - 1) / 4) * sr**2
    if variance <= 0:
        raise ValueError("DSR variance estimate is non-positive for these returns")
    z_score = (sr - expected_max_sr) * math.sqrt(len(values) - 1) / math.sqrt(variance)
    probability = NormalDist().cdf(z_score)
    return {
        "observations": int(len(values)),
        "trials": int(trials),
        "daily_sharpe": float(sr),
        "annualized_sharpe": float(sr * math.sqrt(annualization)),
        "expected_max_daily_sharpe_under_null": float(expected_max_sr),
        "dsr": float(probability),
        "skewness": skew,
        "kurtosis": raw_kurtosis,
        "interpretation": "DSR is the probability the observed Sharpe exceeds the multiple-testing-adjusted null benchmark.",
    }


def parameter_value(configuration: dict, dotted_path: str):
    value = configuration
    for part in dotted_path.split("."):
        if isinstance(value, list):
            value = value[int(part)]
        elif isinstance(value, dict):
            value = value[part]
        else:
            raise KeyError(dotted_path)
    return value
