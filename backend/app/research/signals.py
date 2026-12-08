"""Evaluate strategy rules into date-indexed boolean entry and exit signals."""

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from app.research.indicators import INDICATORS, IndicatorEngine, _columns
from app.schemas.strategy import (
    Comparison,
    Condition,
    ConstantOperand,
    IndicatorOperand,
    PriceOperand,
    RuleSet,
    StrategyDefinition,
)


@dataclass(frozen=True)
class SignalSet:
    entries: pd.Series
    exits: pd.Series


def _operand_values(operand, data: pd.DataFrame, engine: IndicatorEngine, benchmark_close, indicator_values=None):
    if isinstance(operand, ConstantOperand):
        return pd.Series(operand.value, index=data.index, dtype=float)
    if isinstance(operand, PriceOperand):
        if operand.field not in data:
            raise ValueError(f"Price field not present in input data: {operand.field}")
        return data[operand.field]
    if isinstance(operand, IndicatorOperand):
        cached = indicator_values.get(operand.name) if indicator_values is not None else None
        defaults = INDICATORS[operand.name][1]
        if cached is not None and {**defaults, **operand.parameters} == defaults:
            if operand.name not in {"RS_20", "RS_55"} or cached.notna().any():
                return cached.reindex(data.index)
        return engine.calculate(data, operand.name, operand.parameters, benchmark_close)
    raise TypeError(f"Unsupported rule operand: {type(operand).__name__}")


def evaluate_condition(
    condition: Condition,
    data: pd.DataFrame,
    engine: IndicatorEngine | None = None,
    benchmark_close: pd.Series | None = None,
    indicator_values: dict[str, pd.Series] | None = None,
) -> pd.Series:
    """Use only the current and prior observations; comparisons never look ahead."""
    engine = engine or IndicatorEngine()
    left = _operand_values(condition.left, data, engine, benchmark_close, indicator_values)
    right = _operand_values(condition.right, data, engine, benchmark_close, indicator_values)
    operations: dict[Comparison, Callable] = {
        Comparison.GREATER: lambda a, b: a > b,
        Comparison.GREATER_EQUAL: lambda a, b: a >= b,
        Comparison.LESS: lambda a, b: a < b,
        Comparison.LESS_EQUAL: lambda a, b: a <= b,
        Comparison.EQUAL: lambda a, b: a == b,
        Comparison.CROSSES_ABOVE: lambda a, b: (a.shift(1) <= b.shift(1)) & (a > b),
        Comparison.CROSSES_BELOW: lambda a, b: (a.shift(1) >= b.shift(1)) & (a < b),
    }
    return operations[condition.operator](left, right).fillna(False).astype(bool)


def evaluate_rules(
    rules: RuleSet,
    prices: pd.DataFrame,
    engine: IndicatorEngine | None = None,
    benchmark_close: pd.Series | None = None,
    indicator_values: dict[str, pd.Series] | None = None,
) -> pd.Series:
    data = _columns(prices)
    if not data.index.is_monotonic_increasing or not data.index.is_unique:
        raise ValueError("Price index must be unique and sorted in ascending time order")
    signals = [
        evaluate_condition(condition, data, engine, benchmark_close, indicator_values)
        for condition in rules.conditions
    ]
    combined = signals[0]
    for signal in signals[1:]:
        combined = combined & signal if rules.logic.value == "AND" else combined | signal
    return combined.fillna(False).astype(bool)


def generate_signals(
    strategy: StrategyDefinition,
    prices: pd.DataFrame,
    benchmark_close: pd.Series | None = None,
    indicator_values: dict[str, pd.Series] | None = None,
) -> SignalSet:
    engine = IndicatorEngine()
    return SignalSet(
        entries=evaluate_rules(strategy.entry, prices, engine, benchmark_close, indicator_values),
        exits=evaluate_rules(strategy.exit, prices, engine, benchmark_close, indicator_values),
    )
