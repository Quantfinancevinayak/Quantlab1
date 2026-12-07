from decimal import Decimal
from math import sin

import pandas as pd

from app.models import HistoricalPrice, Security, Strategy
from app.schemas.backtest import BacktestRequest
from app.schemas.strategy import StrategyDefinition
from app.schemas.validation import (
    CPCVRequest,
    DSRRequest,
    PBORequest,
    ParameterSensitivityRequest,
    PurgedCVRequest,
    TimeSeriesCVRequest,
    WalkForwardRequest,
)
from app.services.backtest_service import run_and_persist_backtest
from app.services.validation_service import (
    execute_cpcv,
    execute_dsr,
    execute_pbo,
    execute_purged_cv,
    execute_sensitivity,
    execute_timeseries_cv,
    execute_walk_forward,
)


def test_all_validation_services_run_on_persisted_candidate_data(session):
    dates = list(pd.bdate_range("2024-01-01", periods=260).date)
    security = Security(symbol="CVTEST", exchange="NSE", instrument_type="EQUITY")
    session.add(security)
    session.flush()
    for index, day in enumerate(dates):
        close = Decimal(str(100 + index * 0.03 + sin(index / 4) * 2))
        session.add(HistoricalPrice(
            security_id=security.id, date=day, open=close, high=close + 1,
            low=close - 1, close=close, adjusted_close=close, volume=1000,
            source="validation-fixture",
        ))
    session.commit()

    candidates = []
    for name, threshold in (("CV candidate A", -1), ("CV candidate B", 200)):
        configuration = StrategyDefinition.model_validate({
            "name": name,
            "universe": {"name": "CV fixture", "mode": "custom", "symbols": ["CVTEST"]},
            "entry": {"conditions": [{
                "left": {"type": "price", "field": "close"}, "operator": ">",
                "right": {"type": "constant", "value": threshold},
            }]},
            "exit": {"conditions": [{
                "left": {"type": "price", "field": "close"}, "operator": "<",
                "right": {"type": "constant", "value": 0},
            }]},
        })
        strategy = Strategy(
            name=name, description="validation smoke fixture",
            configuration_json=configuration.model_dump(mode="json"),
        )
        session.add(strategy)
        session.commit()
        run, _ = run_and_persist_backtest(session, BacktestRequest(
            strategy_id=strategy.id,
            start_date=dates[80],
            end_date=dates[-1],
            benchmark_symbol=None,
        ))
        candidates.append(run)

    run_ids = [run.id for run in candidates]
    validations = [
        execute_walk_forward(session, WalkForwardRequest(
            backtest_run_ids=run_ids, train_size=60, test_size=20, step_size=20, max_folds=10,
        )),
        execute_timeseries_cv(session, TimeSeriesCVRequest(
            backtest_run_id=run_ids[0], n_splits=5, test_size=15,
        )),
        execute_purged_cv(session, PurgedCVRequest(
            backtest_run_id=run_ids[0], n_splits=5, label_horizon=2, embargo=2,
        )),
        execute_cpcv(session, CPCVRequest(
            backtest_run_ids=run_ids, n_groups=6, n_test_groups=2,
            label_horizon=2, embargo=2,
        )),
        execute_pbo(session, PBORequest(backtest_run_ids=run_ids, n_blocks=8)),
        execute_dsr(session, DSRRequest(backtest_run_id=run_ids[0], number_of_trials=2)),
        execute_sensitivity(session, ParameterSensitivityRequest(
            backtest_run_ids=run_ids, parameter_path="entry.conditions.0.right.value", metric="sharpe",
        )),
    ]

    assert [item.validation_method for item in validations] == [
        "walk_forward", "timeseries_cv", "purged_cv", "cpcv", "pbo", "dsr", "parameter_sensitivity",
    ]
    assert validations[0].results_json["folds"]
    assert validations[1].results_json["folds"]
    assert validations[2].results_json["folds"]
    assert validations[3].results_json["oos_paths"]
    assert 0 <= validations[4].results_json["pbo"] <= 1
    assert 0 <= validations[5].results_json["dsr"] <= 1
    assert len(validations[6].results_json["points"]) == 2
