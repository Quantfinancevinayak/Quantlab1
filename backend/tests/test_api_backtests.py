from datetime import date
from decimal import Decimal

from app.api.v1.backtests import (get_drawdown, get_equity_curve, get_metrics,
                                  get_positions, get_run, run as enqueue_backtest)
from app.main import indicators
from app.models import (BacktestMetric, BacktestRun, DailyPortfolioReturn,
                        HistoricalPrice, PortfolioPosition, Security, Strategy)
from app.research.indicators import INDICATORS
from app.schemas.backtest import BacktestRequest


def test_api_queues_backtest_and_exposes_results(session):
    strategy = Strategy(name="API test", description="", configuration_json={
        "name": "API test",
        "universe": {"name": "API test", "mode": "custom", "symbols": ["ABC"]},
        "entry": {"conditions": [{"left": {"type": "price", "field": "close"},
                                   "operator": ">", "right": {"type": "constant", "value": 1}}]},
        "exit": {"conditions": [{"left": {"type": "price", "field": "close"},
                                  "operator": "<", "right": {"type": "constant", "value": 0}}]},
    })
    session.add(strategy)
    session.commit()
    security = Security(symbol="ABC", exchange="NSE", instrument_type="EQUITY")
    session.add(security)
    session.flush()
    session.add_all([
        HistoricalPrice(
            security_id=security.id, date=date(2026, 3, day), open=Decimal("10"),
            high=Decimal("11"), low=Decimal("9"), close=Decimal("10"),
            adjusted_close=Decimal("10"), volume=100, source="test",
        ) for day in (30, 31)
    ] + [HistoricalPrice(
        security_id=security.id, date=date(2026, 4, 1), open=Decimal("10"),
        high=Decimal("11"), low=Decimal("9"), close=Decimal("10"),
        adjusted_close=Decimal("10"), volume=100, source="test",
    )])
    session.commit()

    definitions = indicators()
    assert {item["name"] for item in definitions} == set(INDICATORS)

    response = enqueue_backtest(BacktestRequest(
        strategy_id=strategy.id,
        start_date=date(2026, 3, 30),
        end_date=date(2026, 4, 2),
        benchmark_symbol=None,
    ), session)
    run_id = response["backtest_run_id"]
    assert response["status"] == "queued"
    assert get_run(run_id, session)["status"] == "queued"

    run = session.get(BacktestRun, run_id)
    run.status = "completed"
    session.add(BacktestMetric(backtest_run_id=run_id, total_trades=1, total_return=Decimal("0.1")))
    session.add(DailyPortfolioReturn(
        backtest_run_id=run_id, date=date(2026, 4, 1), portfolio_return=Decimal("0.1"),
        portfolio_value=Decimal("110000"), drawdown=Decimal("0"),
    ))
    session.add_all([
        DailyPortfolioReturn(backtest_run_id=run_id, date=date(2026, 4, day),
            portfolio_return=Decimal("0.01"), portfolio_value=Decimal("111000" + str(day)),
            drawdown=Decimal("-0.01")) for day in (2, 3, 4)
    ])
    session.commit()

    detail = get_run(run_id, session)
    assert detail["status"] == "completed"
    assert "metrics" not in detail
    assert get_metrics(run_id, db=session)["total_return"] == 0.1
    curve = get_equity_curve(run_id, limit=2000, offset=0, max_points=2, db=session)
    assert curve["items"][0]["portfolio_value"] == 110000
    assert curve["items"][-1]["date"] == "2026-04-04"
    assert curve["total"] == 4
    assert len(curve["items"]) <= 2
    assert get_drawdown(run_id, limit=2000, offset=0, max_points=1500, db=session)["items"][0]["drawdown"] == 0

    session.add(PortfolioPosition(
        backtest_run_id=run_id, date=date(2026, 4, 1), security_id=security.id,
        quantity=Decimal("2"), entry_price=Decimal("50"), market_value=Decimal("100"),
        portfolio_weight=Decimal("0.1"),
    ))
    session.commit()
    assert get_positions(run_id, date(2026, 4, 1), session)["items"][0]["symbol"] == "ABC"
