from datetime import date

import pandas as pd

from app.research.backtest import (
    CorporateActionEvent, _cost_breakdown, _rebalance_dates, run_backtest,
)
from app.schemas.backtest import BacktestRequest, TransactionCostConfig
from app.schemas.strategy import StrategyDefinition


def test_rebalance_dates_are_quarterly_or_semiannual_only():
    days = [date(2024, 3, 28), date(2024, 3, 29), date(2024, 4, 1),
            date(2024, 6, 27), date(2024, 6, 28), date(2024, 7, 1),
            date(2024, 12, 30), date(2024, 12, 31), date(2025, 1, 2)]

    assert _rebalance_dates(days, "quarterly") == {date(2024, 3, 29), date(2024, 6, 28), date(2024, 12, 31)}
    assert _rebalance_dates(days, "semiannual") == {date(2024, 6, 28), date(2024, 12, 31)}


def test_cost_model_charges_nonzero_fees_and_slippage():
    costs = _cost_breakdown(100_000, "BUY", TransactionCostConfig())

    assert costs["stt"] == 100
    assert costs["stamp_duty"] == 15
    assert costs["slippage"] == 50
    assert costs["total"] > costs["stt"]


def test_signal_at_close_fills_next_open_and_exit_is_next_open():
    strategy = StrategyDefinition.model_validate({
        "name": "Next open test",
        "universe": {"name": "TEST", "mode": "custom", "symbols": ["ABC.NS"]},
        "entry": {"logic": "AND", "conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 10},
        }]},
        "exit": {"logic": "OR", "conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 11.5},
        }]},
    })
    index = pd.to_datetime(["2026-03-27", "2026-03-30", "2026-03-31", "2026-04-01", "2026-04-02"])
    frame = pd.DataFrame({
        "Open": [9.9, 10.5, 10.6, 11.0, 12.0],
        "High": [10.2, 10.8, 11.0, 12.2, 12.6],
        "Low": [9.8, 10.4, 10.5, 10.9, 11.8],
        "Close": [10.0, 10.6, 10.7, 12.0, 12.5],
        "Volume": [1000] * 5,
    }, index=index)
    request = BacktestRequest(
        strategy_id=1, start_date=date(2026, 3, 30), end_date=date(2026, 4, 2),
        initial_capital=100_000,
    )

    result = run_backtest(strategy, {"ABC.NS": frame}, request)

    assert result.trades["side"].tolist() == ["BUY", "SELL"]
    assert result.trades["date"].tolist() == [date(2026, 4, 1), date(2026, 4, 2)]
    assert result.trades["reference_price"].tolist() == [11.0, 12.0]
    assert result.trades["execution_price"].iloc[0] > result.trades["reference_price"].iloc[0]
    assert result.trades["total_costs"].gt(0).all()
    assert result.metrics["total_trades"] == 2
    assert len(result.equity_curve) == 4


def test_walk_forward_fold_can_liquidate_at_final_close_with_sell_fees():
    strategy = StrategyDefinition.model_validate({
        "name": "Fold liquidation",
        "universe": {"name": "TEST", "mode": "custom", "symbols": ["ABC.NS"]},
        "entry": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 10},
        }]},
        "exit": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": "<",
            "right": {"type": "constant", "value": 0},
        }]},
    })
    index = pd.to_datetime(["2026-03-27", "2026-03-30", "2026-03-31", "2026-04-01", "2026-04-02"])
    frame = pd.DataFrame({
        "Open": [9.9, 10.5, 10.6, 11.0, 12.0],
        "High": [10.2, 10.8, 11.0, 12.2, 12.6],
        "Low": [9.8, 10.4, 10.5, 10.9, 11.8],
        "Close": [10.0, 10.6, 10.7, 12.0, 12.5],
        "Volume": [1000] * 5,
    }, index=index)

    result = run_backtest(
        strategy,
        {"ABC.NS": frame},
        BacktestRequest(
            strategy_id=1,
            start_date=date(2026, 3, 30),
            end_date=date(2026, 4, 2),
            liquidate_at_end=True,
        ),
    )

    assert result.trades["side"].tolist() == ["BUY", "SELL"]
    assert result.trades.iloc[-1]["reason"] == "WALK_FORWARD_LIQUIDATION"
    assert result.trades.iloc[-1]["date"] == date(2026, 4, 2)
    assert result.trades.iloc[-1]["total_costs"] > 0
    assert result.positions[result.positions["date"] == date(2026, 4, 2)].empty


def test_close_history_before_requested_start_is_retained_for_indicator_warmup():
    strategy = StrategyDefinition.model_validate({
        "name": "Warmup", "universe": {"name": "TEST", "mode": "custom", "symbols": ["ABC"]},
        "entry": {"conditions": [{
            "left": {"type": "indicator", "name": "SMA", "parameters": {"period": 3}},
            "operator": ">", "right": {"type": "constant", "value": 0},
        }]},
        "exit": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": "<",
            "right": {"type": "constant", "value": 0},
        }]},
    })
    index = pd.to_datetime(["2026-03-27", "2026-03-30", "2026-03-31", "2026-04-01"])
    close = [10, 11, 12, 13]
    frame = pd.DataFrame({"Open": close, "High": [v + 1 for v in close],
                          "Low": [v - 1 for v in close], "Close": close,
                          "Volume": [100] * 4}, index=index)
    request = BacktestRequest(strategy_id=1, start_date=date(2026, 3, 30), end_date=date(2026, 4, 1))

    output = run_backtest(strategy, {"ABC": frame}, request)

    assert output.equity_curve.index.tolist() == [date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1)]


def test_split_adjusted_history_is_restored_then_share_quantity_is_split():
    strategy = StrategyDefinition.model_validate({
        "name": "Split test", "universe": {"name": "TEST", "mode": "custom", "symbols": ["ABC"]},
        "entry": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 90},
        }]},
        "exit": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": "<",
            "right": {"type": "constant", "value": 0},
        }]},
    })
    index = pd.to_datetime(["2024-12-30", "2024-12-31", "2025-01-02", "2025-01-03"])
    # Provider bars before a 2:1 split are on the post-split price/volume basis.
    frame = pd.DataFrame({
        "Open": [50, 50, 50, 50], "High": [51, 51, 51, 51],
        "Low": [49, 49, 49, 49], "Close": [50, 50, 50, 50],
        "Volume": [2000, 2000, 2000, 2000],
    }, index=index)
    result = run_backtest(
        strategy,
        {"ABC": frame},
        BacktestRequest(strategy_id=1, start_date=date(2024, 12, 30), end_date=date(2025, 1, 3),
                        persist_daily_positions=True),
        actions_by_symbol={"ABC": [CorporateActionEvent(date(2025, 1, 3), "SPLIT", 2)]},
    )

    assert result.trades.iloc[0]["date"] == date(2025, 1, 2)
    assert result.trades.iloc[0]["reference_price"] == 100
    assert result.positions.iloc[-1]["quantity"] == result.positions.iloc[-2]["quantity"] * 2
    assert abs(result.equity_curve.loc[date(2025, 1, 3), "portfolio_value"] -
               result.equity_curve.loc[date(2025, 1, 2), "portfolio_value"]) < 1
