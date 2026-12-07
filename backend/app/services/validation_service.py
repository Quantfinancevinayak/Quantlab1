"""Validation analyses over persisted backtest candidate runs and return streams."""

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BacktestMetric, BacktestRun, DailyPortfolioReturn, Strategy, ValidationRun
from app.research.validation import (
    cpcv_path_groups,
    deflated_sharpe_ratio,
    parameter_value,
    probability_of_backtest_overfitting,
    purged_cpcv_splits,
    purged_kfold_splits,
    summarize_returns,
    time_series_splits,
)
from app.schemas.validation import (
    CPCVRequest,
    DSRRequest,
    PBORequest,
    ParameterSensitivityRequest,
    PurgedCVRequest,
    TimeSeriesCVRequest,
    WalkForwardRequest,
)
from app.schemas.backtest import BacktestRequest
from app.services.backtest_service import run_and_persist_backtest
from app.research.validation import walk_forward_splits


def _return_matrix(session: Session, run_ids: list[int]) -> pd.DataFrame:
    if len(set(run_ids)) != len(run_ids):
        raise ValueError("backtest_run_ids must be unique")
    rows_by_run: dict[int, dict] = {}
    for run_id in run_ids:
        run = session.get(BacktestRun, run_id)
        if run is None or run.status != "completed":
            raise ValueError(f"Backtest run {run_id} is missing or not completed")
        rows = session.scalars(
            select(DailyPortfolioReturn)
            .where(DailyPortfolioReturn.backtest_run_id == run_id)
            .order_by(DailyPortfolioReturn.date)
        )
        rows_by_run[run_id] = {row.date: float(row.portfolio_return) for row in rows}
    common_dates = set.intersection(*(set(values) for values in rows_by_run.values()))
    if len(common_dates) < 4:
        raise ValueError("Backtest runs need at least four common daily observations")
    dates = sorted(common_dates)
    frame = pd.DataFrame(
        {str(run_id): [rows_by_run[run_id][day] for day in dates] for run_id in run_ids},
        index=pd.to_datetime(dates),
    )
    if not np.isfinite(frame.to_numpy()).all():
        raise ValueError("Candidate daily returns contain non-finite values")
    return frame


def _save(
    session: Session,
    method: str,
    run_ids: list[int],
    config: dict,
    results: dict,
) -> ValidationRun:
    record = ValidationRun(
        backtest_run_id=run_ids[0] if run_ids else None,
        validation_method=method,
        configuration_json={**config, "backtest_run_ids": run_ids},
        results_json=results,
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return record


def execute_walk_forward(session: Session, payload: WalkForwardRequest) -> ValidationRun:
    returns = _return_matrix(session, payload.backtest_run_ids)
    folds = walk_forward_splits(
        len(returns), payload.train_size, payload.test_size, payload.step_size,
        gap=payload.gap, expanding=payload.expanding,
    )
    if len(folds) > payload.max_folds:
        raise ValueError(
            f"Request creates {len(folds)} folds, above max_folds={payload.max_folds}; "
            "increase step_size or max_folds"
        )

    candidate_runs = [session.get(BacktestRun, run_id) for run_id in payload.backtest_run_ids]
    settings = []
    for run in candidate_runs:
        configuration = {
            key: value for key, value in run.execution_parameters.items()
            if key in BacktestRequest.model_fields
        }
        configuration.pop("strategy_id", None)
        configuration.pop("start_date", None)
        configuration.pop("end_date", None)
        settings.append(configuration)
    if any(configuration != settings[0] for configuration in settings[1:]):
        raise ValueError(
            "Walk-forward candidate runs must use identical portfolio and cost settings; "
            "only their strategy configurations should differ"
        )

    oos_returns: dict[pd.Timestamp, float] = {}
    fold_results = []
    generated_run_ids = []
    for fold_no, split in enumerate(folds, start=1):
        train_start = returns.index[split.train[0]].date()
        train_end = returns.index[split.train[-1]].date()
        test_start = returns.index[split.test[0]].date()
        test_end = returns.index[split.test[-1]].date()
        training_scores: dict[str, float] = {}
        training_run_ids: dict[str, int] = {}
        for candidate_run in candidate_runs:
            replay = {
                **{key: value for key, value in candidate_run.execution_parameters.items()
                   if key in BacktestRequest.model_fields},
                "strategy_id": candidate_run.strategy_id,
                "start_date": train_start,
                "end_date": train_end,
                "liquidate_at_end": True,
            }
            train_run, _ = run_and_persist_backtest(session, BacktestRequest.model_validate(replay))
            generated_run_ids.append(train_run.id)
            training_run_ids[str(candidate_run.id)] = train_run.id
            train_stream = _return_matrix(session, [train_run.id])[str(train_run.id)]
            score = summarize_returns(train_stream)[payload.objective]
            if score is not None and np.isfinite(score):
                training_scores[str(candidate_run.id)] = score
        if not training_scores:
            raise ValueError(f"No candidate produced a valid training score in fold {fold_no}")
        selected_id = max(sorted(training_scores), key=lambda item: training_scores[item])
        selected_candidate = next(run for run in candidate_runs if str(run.id) == selected_id)
        replay = {
            **{key: value for key, value in selected_candidate.execution_parameters.items()
               if key in BacktestRequest.model_fields},
            "strategy_id": selected_candidate.strategy_id,
            "start_date": test_start,
            "end_date": test_end,
            "liquidate_at_end": True,
        }
        test_run, _ = run_and_persist_backtest(session, BacktestRequest.model_validate(replay))
        generated_run_ids.append(test_run.id)
        test_stream = _return_matrix(session, [test_run.id])[str(test_run.id)]
        for day, value in test_stream.items():
            oos_returns[pd.Timestamp(day)] = float(value)
        fold_results.append({
            "fold": fold_no,
            "training_start": str(train_start),
            "training_end": str(train_end),
            "test_start": str(test_start),
            "test_end": str(test_end),
            "selected_candidate_run_id": int(selected_id),
            "training_scores": training_scores,
            "training_backtest_run_ids": training_run_ids,
            "oos_backtest_run_id": test_run.id,
            "oos_metrics": summarize_returns(test_stream),
        })

    first_oos = min(oos_returns)
    last_oos = max(oos_returns)
    combined_dates = [day for day in returns.index if first_oos <= day <= last_oos]
    combined = pd.Series(
        [oos_returns.get(day, 0.0) for day in combined_dates], index=combined_dates, dtype=float
    )
    results = {
        "objective": payload.objective,
        "folds": fold_results,
        "combined_oos": {
            "dates": [str(day.date()) for day in combined.index],
            "returns": [float(value) for value in combined],
            "metrics": summarize_returns(combined),
        },
        "generated_backtest_run_ids": generated_run_ids,
        "interpretation": (
            "Each fold reruns every candidate on its training interval, selects using training returns only, "
            "then reruns the selected strategy on the later test interval with fresh cash and positions. "
            "The portfolio is liquidated at each fold's final close with configured sell costs. "
            "Any gap between OOS windows is treated as cash with zero return."
        ),
    }
    return _save(session, "walk_forward", payload.backtest_run_ids, payload.model_dump(mode="json"), results)


def execute_timeseries_cv(session: Session, payload: TimeSeriesCVRequest) -> ValidationRun:
    returns = _return_matrix(session, [payload.backtest_run_id])[str(payload.backtest_run_id)]
    folds = time_series_splits(
        len(returns), payload.n_splits, payload.test_size, payload.gap, payload.max_train_size
    )
    results = {
        "folds": [
            {
                "fold": i,
                "train_start": str(returns.index[split.train[0]]),
                "train_end": str(returns.index[split.train[-1]]),
                "test_start": str(returns.index[split.test[0]]),
                "test_end": str(returns.index[split.test[-1]]),
                "train_metrics": summarize_returns(returns.iloc[split.train]),
                "test_metrics": summarize_returns(returns.iloc[split.test]),
            }
            for i, split in enumerate(folds, start=1)
        ],
        "method_note": "Chronological diagnostic on an existing fixed strategy return stream; it is not a substitute for walk-forward strategy selection.",
    }
    return _save(session, "timeseries_cv", [payload.backtest_run_id], payload.model_dump(mode="json"), results)


def execute_purged_cv(session: Session, payload: PurgedCVRequest) -> ValidationRun:
    returns = _return_matrix(session, [payload.backtest_run_id])[str(payload.backtest_run_id)]
    n = len(returns)
    label_end = np.minimum(np.arange(n) + payload.label_horizon, n - 1)
    folds = purged_kfold_splits(
        n, payload.n_splits, label_start=np.arange(n), label_end=label_end, embargo=payload.embargo
    )
    results = {
        "folds": [
            {
                "fold": i,
                "train_observations_after_purge": int(len(split.train)),
                "test_observations": int(len(split.test)),
                "test_start": str(returns.index[split.test[0]]),
                "test_end": str(returns.index[split.test[-1]]),
                "train_metrics": summarize_returns(returns.iloc[split.train]),
                "test_metrics": summarize_returns(returns.iloc[split.test]),
            }
            for i, split in enumerate(folds, start=1)
        ],
        "label_horizon": payload.label_horizon,
        "embargo_bars": payload.embargo,
        "method_note": "Purging removes training labels whose inclusive information intervals overlap test intervals; this fixed-strategy diagnostic does not train a model.",
    }
    return _save(session, "purged_cv", [payload.backtest_run_id], payload.model_dump(mode="json"), results)


def execute_cpcv(session: Session, payload: CPCVRequest) -> ValidationRun:
    returns = _return_matrix(session, payload.backtest_run_ids)
    n = len(returns)
    label_end = np.minimum(np.arange(n) + payload.label_horizon, n - 1)
    splits = purged_cpcv_splits(
        n, payload.n_groups, payload.n_test_groups,
        label_start=np.arange(n), label_end=label_end, embargo=payload.embargo,
    )
    group_indices = [group for group in np.array_split(np.arange(n), payload.n_groups)]
    selected_by_test_groups: dict[tuple[int, ...], pd.Series] = {}
    split_summary = []
    for split in splits:
        scores = {
            name: summarize_returns(returns.iloc[split.train][name])["sharpe"]
            for name in returns.columns
        }
        valid_scores = {name: value for name, value in scores.items() if value is not None and np.isfinite(value)}
        if not valid_scores:
            raise ValueError(f"No valid training score for CPCV test groups {split.test_groups}")
        selected = max(sorted(valid_scores), key=lambda name: valid_scores[name])
        test_stream = returns.iloc[split.test][selected]
        selected_by_test_groups[split.test_groups] = test_stream
        split_summary.append({
            "test_groups": list(split.test_groups),
            "selected_candidate": selected,
            "train_observations_after_purge": int(len(split.train)),
            "oos_metrics": summarize_returns(test_stream),
        })

    paths = []
    for path_no, path_groups in enumerate(cpcv_path_groups(payload.n_groups, payload.n_test_groups), start=1):
        pieces = []
        for test_group_key in path_groups:
            key = tuple(sorted(test_group_key))
            selected_stream = selected_by_test_groups[key]
            group_ids = list(test_group_key)
            indices = np.concatenate([group_indices[group_id] for group_id in group_ids])
            pieces.append(selected_stream.reindex(returns.index[indices]))
        path_returns = pd.concat(pieces).sort_index()
        paths.append({"path": path_no, "test_groups": [list(x) for x in path_groups],
                      "metrics": summarize_returns(path_returns)})
    results = {
        "n_groups": payload.n_groups,
        "n_test_groups": payload.n_test_groups,
        "split_count": len(splits),
        "splits": split_summary,
        "oos_paths": paths,
        "label_horizon": payload.label_horizon,
        "embargo_bars": payload.embargo,
        "method_note": "CPCV is a robustness diagnostic. Candidate selection is performed independently within each purged training split.",
    }
    return _save(session, "cpcv", payload.backtest_run_ids, payload.model_dump(mode="json"), results)


def execute_pbo(session: Session, payload: PBORequest) -> ValidationRun:
    returns = _return_matrix(session, payload.backtest_run_ids)
    blocks = [block for block in np.array_split(np.arange(len(returns)), payload.n_blocks) if len(block)]
    if len(blocks) != payload.n_blocks:
        raise ValueError("n_blocks cannot exceed the common return sample count")
    if min(map(len, blocks)) < 2:
        raise ValueError("Each PBO block needs at least two observations to estimate Sharpe")

    def block_sharpe(run_id: int, block: np.ndarray) -> float:
        score = summarize_returns(returns.iloc[block][str(run_id)])["sharpe"]
        return float(score) if score is not None else 0.0

    scores = pd.DataFrame(
        {
            str(run_id): [block_sharpe(run_id, block) for block in blocks]
            for run_id in payload.backtest_run_ids
        },
        index=range(payload.n_blocks),
    ).T
    results = probability_of_backtest_overfitting(scores)
    results["n_blocks"] = payload.n_blocks
    results["method_note"] = (
        "CSCV PBO uses saved candidate strategies as trials and symmetric contiguous time-block partitions. "
        "A flat block with undefined Sharpe receives a neutral score of 0."
    )
    return _save(session, "pbo", payload.backtest_run_ids, payload.model_dump(mode="json"), results)


def execute_dsr(session: Session, payload: DSRRequest) -> ValidationRun:
    returns = _return_matrix(session, [payload.backtest_run_id])[str(payload.backtest_run_id)]
    results = deflated_sharpe_ratio(returns, payload.number_of_trials)
    results["method_note"] = "The expected-maximum Sharpe benchmark uses the null standard error and reported trial count."
    return _save(session, "dsr", [payload.backtest_run_id], payload.model_dump(mode="json"), results)


def execute_sensitivity(session: Session, payload: ParameterSensitivityRequest) -> ValidationRun:
    if len(set(payload.backtest_run_ids)) != len(payload.backtest_run_ids):
        raise ValueError("backtest_run_ids must be unique")
    points = []
    for run_id in payload.backtest_run_ids:
        run = session.get(BacktestRun, run_id)
        if run is None or run.status != "completed":
            raise ValueError(f"Backtest run {run_id} is missing or not completed")
        strategy = session.get(Strategy, run.strategy_id)
        metric = session.scalar(select(BacktestMetric).where(BacktestMetric.backtest_run_id == run_id))
        if strategy is None or metric is None:
            raise ValueError(f"Backtest run {run_id} lacks its strategy or metrics")
        try:
            value = parameter_value(strategy.configuration_json, payload.parameter_path)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"Parameter path not found in strategy {run_id}: {payload.parameter_path}") from exc
        score = getattr(metric, payload.metric)
        points.append({
            "backtest_run_id": run_id,
            "strategy_id": strategy.id,
            "parameter_value": value,
            "metric": float(score) if score is not None else None,
        })
    results = {
        "parameter_path": payload.parameter_path,
        "metric": payload.metric,
        "points": points,
        "method_note": "This compares previously run parameter variants; it does not launch new backtests.",
    }
    return _save(session, "parameter_sensitivity", payload.backtest_run_ids, payload.model_dump(mode="json"), results)
