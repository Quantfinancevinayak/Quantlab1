from pathlib import Path

import pandas as pd
import pytest

from app.research.indicators import IndicatorEngine
from app.research.signals import evaluate_condition, generate_signals
from app.schemas.strategy import StrategyDefinition
from app.schemas.strategy import UniverseSelection
from app.services.universe_service import resolve_universe


def prices(close):
    index = pd.date_range("2024-01-01", periods=len(close), freq="B")
    return pd.DataFrame(
        {"Open": close, "High": [value + 1 for value in close],
         "Low": [value - 1 for value in close], "Close": close,
         "Volume": [100] * len(close)},
        index=index,
    )


def test_sma_and_rsi_have_expected_warmup_and_values():
    frame = prices([1, 2, 3, 4, 5, 6])
    engine = IndicatorEngine()
    average = engine.calculate(frame, "sma", {"period": 3})
    strength = engine.calculate(frame, "RSI", {"period": 3})

    assert pd.isna(average.iloc[1])
    assert average.iloc[2] == 2
    assert strength.iloc[-1] == 100


def test_indicator_values_do_not_change_when_future_rows_are_appended():
    engine = IndicatorEngine()
    frame = prices([10, 11, 9, 12, 13, 12, 14])
    full = engine.calculate(frame, "EMA", {"period": 3})
    shortened = engine.calculate(frame.iloc[:-1], "EMA", {"period": 3})

    pd.testing.assert_series_equal(full.iloc[:-1], shortened)


def test_stochastic_rsi_and_indicator_lookback_metadata():
    engine = IndicatorEngine()
    frame = prices([float(value) for value in range(1, 61)])
    values = engine.calculate(frame, "STOCHASTIC_RSI", {
        "rsi_period": 5, "stoch_period": 5, "smooth_k": 2, "component": "k"
    })
    definition = next(item for item in engine.definitions() if item["name"] == "RSI")

    assert values.dropna().between(0, 100).all()
    assert definition["description"]
    assert definition["required_lookback"] == 15


def test_relative_strength_20_and_55_match_stock_to_benchmark_return_formula():
    stock = pd.Series(range(100, 180), dtype=float)
    benchmark = pd.Series(range(200, 280), dtype=float)
    frame = pd.DataFrame({"close": stock})
    engine = IndicatorEngine()

    for name, period in (("RS_20", 20), ("RS_55", 55)):
        values = engine.calculate(frame, name, {"period": period}, benchmark)
        expected = (stock / stock.shift(period)) / (benchmark / benchmark.shift(period)) - 1
        pd.testing.assert_series_equal(values, expected.rename(name))


def test_cross_above_uses_current_and_previous_dates_only():
    strategy = StrategyDefinition.model_validate(
        {
            "name": "Crossing test",
            "entry": {"logic": "AND", "conditions": [
                {"left": {"type": "price", "field": "close"}, "operator": "crosses_above",
                 "right": {"type": "constant", "value": 3}}
            ]},
            "exit": {"logic": "OR", "conditions": [
                {"left": {"type": "price", "field": "close"}, "operator": "<",
                 "right": {"type": "constant", "value": 0}}
            ]},
        }
    )
    generated = generate_signals(strategy, prices([1, 2, 4, 5]))

    assert generated.entries.tolist() == [False, False, True, False]
    assert not generated.exits.any()
    assert strategy.universe.survivorship_biased is True
    assert strategy.universe.completeness == "incomplete_user_seed"


def test_seed_universe_is_resolved_and_labeled_incomplete():
    universe = resolve_universe(UniverseSelection())
    assert len(universe.symbols) == 498
    assert universe.completeness == "incomplete_user_seed"
    assert universe.survivorship_biased is True


def test_strategy_rejects_unknown_indicators_and_parameters():
    base = {
        "name": "Invalid", "entry": {"conditions": [
            {"left": {"type": "indicator", "name": "made_up", "parameters": {}},
             "operator": ">", "right": {"type": "constant", "value": 1}}
        ]},
        "exit": {"conditions": [
            {"left": {"type": "price", "field": "close"}, "operator": "<",
             "right": {"type": "constant", "value": 1}}
        ]},
    }
    with pytest.raises(ValueError, match="Unsupported indicator"):
        StrategyDefinition.model_validate(base)


def test_user_seed_contains_498_unique_symbols_and_no_claim_of_500():
    seed_path = Path(__file__).resolve().parents[1] / "data/universes/nifty500_user_seed.csv"
    frame = pd.read_csv(seed_path)
    assert len(frame) == 498
    assert frame["symbol"].is_unique
    assert frame["exchange"].eq("NSE").all()
