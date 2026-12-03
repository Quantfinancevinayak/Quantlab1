from datetime import date
from decimal import Decimal

from app.models import (
    BacktestMetric, BacktestRun, DailyPortfolioReturn, HistoricalPrice, Security, Strategy, Trade,
    IndexConstituent,
)
from app.schemas.backtest import BacktestRequest
from app.schemas.strategy import StrategyDefinition
from app.services.backtest_service import run_and_persist_backtest


def test_backtest_service_persists_run_metrics_curve_and_trades(session):
    strategy_config = StrategyDefinition.model_validate({
        "name": "Persist test",
        "universe": {"name": "TEST", "mode": "custom", "symbols": ["ABC.NS"]},
        "entry": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 10},
        }]},
        "exit": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 11.5},
        }]},
    })
    strategy = Strategy(
        name=strategy_config.name, description="",
        configuration_json=strategy_config.model_dump(mode="json"),
    )
    security = Security(symbol="ABC.NS", exchange="NSE", instrument_type="EQUITY")
    session.add_all([strategy, security])
    session.flush()
    for day, open_price, close in [
        (date(2026, 3, 27), 9.9, 10.0),
        (date(2026, 3, 30), 10.5, 10.6),
        (date(2026, 3, 31), 10.6, 10.7),
        (date(2026, 4, 1), 11.0, 12.0),
        (date(2026, 4, 2), 12.0, 12.5),
    ]:
        session.add(HistoricalPrice(
            security_id=security.id, date=day,
            open=Decimal(str(open_price)), high=Decimal(str(close + 0.2)),
            low=Decimal(str(open_price - 0.1)), close=Decimal(str(close)),
            adjusted_close=Decimal(str(close)), volume=1000, source="fixture",
        ))
    session.commit()

    run, warnings = run_and_persist_backtest(
        session,
        BacktestRequest(
            strategy_id=strategy.id, start_date=date(2026, 3, 30), end_date=date(2026, 4, 2),
        ),
    )

    assert run.status == "completed"
    assert "No benchmark series was supplied." in warnings
    assert "Universe is survivorship-biased current membership." in warnings
    assert session.query(BacktestMetric).count() == 1
    assert session.query(DailyPortfolioReturn).count() == 4
    assert session.query(Trade).count() == 2
    assert session.query(BacktestRun).one().execution_parameters["data_warnings"] == sorted(warnings)


def test_point_in_time_run_only_loads_members_for_formation_dates(session):
    config = StrategyDefinition.model_validate({
        "name": "PIT test",
        "universe": {"name": "Nifty Test", "mode": "point_in_time", "survivorship_biased": False},
        "entry": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": ">",
            "right": {"type": "constant", "value": 1},
        }]},
        "exit": {"conditions": [{
            "left": {"type": "price", "field": "close"}, "operator": "<",
            "right": {"type": "constant", "value": 0},
        }]},
    })
    strategy = Strategy(name=config.name, description="", configuration_json=config.model_dump(mode="json"))
    aaa = Security(symbol="AAA.NS", exchange="NSE", instrument_type="EQUITY")
    bbb = Security(symbol="BBB.NS", exchange="NSE", instrument_type="EQUITY")
    session.add_all([strategy, aaa, bbb])
    session.flush()
    session.add(IndexConstituent(
        security_id=aaa.id, index_name="Nifty Test", valid_from=date(2010, 1, 1),
        valid_to=None, data_source="fixture",
    ))
    for security in (aaa, bbb):
        for day in (date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1)):
            session.add(HistoricalPrice(
                security_id=security.id, date=day, open=Decimal("10"), high=Decimal("11"),
                low=Decimal("9"), close=Decimal("10"), adjusted_close=Decimal("10"),
                volume=100, source="fixture",
            ))
    session.commit()

    run, warnings = run_and_persist_backtest(
        session,
        BacktestRequest(strategy_id=strategy.id, start_date=date(2026, 3, 30), end_date=date(2026, 4, 1)),
    )

    assert run.status == "completed"
    assert all("survivorship-biased" not in warning for warning in warnings)
    trades = session.query(Trade).all()
    assert len(trades) == 1
    assert trades[0].security_id == aaa.id
