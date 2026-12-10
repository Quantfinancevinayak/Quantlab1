"""Load persisted research inputs, execute a backtest, and save immutable outputs."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from itertools import groupby
import json
from typing import Callable

import numpy as np
import pandas as pd
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    BacktestMetric, BacktestRun, CorporateAction, DailyIndicatorSnapshot, DailyPortfolioReturn,
    HistoricalPrice, IndexConstituent, PortfolioPosition, Security, Strategy, Trade,
)
from app.research.backtest import CorporateActionEvent, _rebalance_dates, run_backtest
from app.research.indicators import INDICATORS, IndicatorEngine, required_lookback
from app.research.ranking import SCORE_WEIGHTS, TOP_STOCK_COUNT, rank_candidates
from app.research.signals import generate_signals
from app.schemas.backtest import BacktestRequest
from app.schemas.strategy import IndicatorOperand, StrategyDefinition
from app.services.universe_service import resolve_universe
from app.services.indicator_snapshots import rebuild_indicator_snapshots
from app.repositories.prices import PriceRepository


class BacktestCancelled(Exception):
    """Raised at safe checkpoints after a user cancels a running simulation."""


def _strategy_lookback(strategy: StrategyDefinition) -> int:
    required = 1
    for rules in (strategy.entry, strategy.exit):
        for condition in rules.conditions:
            for operand in (condition.left, condition.right):
                if isinstance(operand, IndicatorOperand):
                    defaults = INDICATORS[operand.name][1]
                    params = {**defaults, **operand.parameters}
                    required = max(required, required_lookback(operand.name, params))
    return required


def _projected_price_frame(rows: list[tuple], *, security_id_first: bool = False) -> pd.DataFrame:
    """Build OHLCV frame from narrow SQL tuples without ORM object overhead."""
    date_offset = 1 if security_id_first else 0
    value_offset = date_offset + 1
    value_columns = ("open", "high", "low", "close", "adjusted_close", "volume")
    return pd.DataFrame.from_records(
        [row[value_offset:value_offset + len(value_columns)] for row in rows],
        columns=value_columns,
        index=pd.to_datetime([row[date_offset] for row in rows]),
    ).apply(pd.to_numeric, errors="coerce")


def _feature_frame(rows: list[tuple], indicator_names: list[str]) -> tuple[pd.DataFrame, dict[str, pd.Series]]:
    columns = ["open", "high", "low", "close", "adjusted_close", "volume"]
    dates = [row[1] for row in rows]
    frame = pd.DataFrame.from_records(
        [row[2:8] for row in rows],
        columns=columns,
        index=dates,
    ).apply(pd.to_numeric, errors="coerce")
    indicators = {
        name.upper(): pd.Series([row[8 + offset] for row in rows], index=dates, dtype=float)
        for offset, name in enumerate(indicator_names)
    }
    return frame, indicators


def _default_snapshot_indicators(strategy: StrategyDefinition) -> list[str]:
    """Return only fixed-default snapshot fields usable by this strategy."""
    names: set[str] = set()
    for rules in (strategy.entry, strategy.exit):
        for condition in rules.conditions:
            for operand in (condition.left, condition.right):
                if not isinstance(operand, IndicatorOperand):
                    continue
                defaults = INDICATORS[operand.name][1]
                if {**defaults, **operand.parameters} == defaults:
                    names.add(operand.name.lower())
    return sorted(names)


def _as_decimal(value: float | None) -> Decimal | None:
    if value is None or not np.isfinite(value):
        return None
    return Decimal(str(float(value)))


def run_and_persist_backtest(
    session: Session,
    payload: BacktestRequest,
    run: BacktestRun | None = None,
    progress_callback: Callable[[int, str], None] | None = None,
) -> tuple[BacktestRun, list[str]]:
    report_progress = progress_callback or (lambda _percent, _phase: None)
    report_progress(3, "Validating strategy and data")
    strategy_row = session.get(Strategy, payload.strategy_id)
    if strategy_row is None:
        raise ValueError(f"Strategy {payload.strategy_id} does not exist")
    strategy = StrategyDefinition.model_validate(strategy_row.configuration_json)
    selection = strategy.universe

    allowed_by_date: dict[date, set[str]] | None = None
    if selection.mode == "point_in_time":
        security_rows = session.execute(
            select(Security.id, Security.symbol)
            .join(IndexConstituent, IndexConstituent.security_id == Security.id)
            .where(
                IndexConstituent.index_name == selection.name,
                IndexConstituent.valid_from <= payload.end_date,
                or_(IndexConstituent.valid_to.is_(None), IndexConstituent.valid_to >= payload.start_date),
            )
            .distinct()
        ).all()
        requested_symbols = {symbol for _, symbol in security_rows}
    else:
        resolved = resolve_universe(selection)
        requested_symbols = set(resolved.symbols)

    securities = list(
        session.scalars(select(Security).where(Security.symbol.in_(requested_symbols)))
    ) if requested_symbols else []
    duplicate_symbols = sorted(
        symbol for symbol in requested_symbols
        if sum(security.symbol == symbol for security in securities) > 1
    )
    if duplicate_symbols:
        raise ValueError(f"Universe has exchange-ambiguous symbols: {', '.join(duplicate_symbols[:10])}")
    security_by_symbol = {security.symbol: security for security in securities}
    missing_securities = sorted(requested_symbols - set(security_by_symbol))
    warnings = list(
        (run.execution_parameters or {}).get("preflight_snapshot", {}).get("warnings", [])
        if run is not None else []
    )
    if missing_securities:
        warnings.append(f"{len(missing_securities)} universe symbols are missing from the security master.")
    if not security_by_symbol:
        raise ValueError("No universe securities are present in the security master")

    security_ids = [security.id for security in security_by_symbol.values()]
    symbol_by_id = {security.id: symbol for symbol, security in security_by_symbol.items()}
    snapshot_ids = set(session.scalars(
        select(DailyIndicatorSnapshot.security_id)
        .where(DailyIndicatorSnapshot.security_id.in_(security_ids))
        .distinct()
    )) if security_ids else set()
    missing_snapshot_ids = sorted(set(security_ids) - snapshot_ids)
    if missing_snapshot_ids:
        # Older/manual price imports are upgraded into the cache on first use.
        rebuild_indicator_snapshots(session, missing_snapshot_ids)
        session.flush()

    warmup_days = timedelta(days=max(_strategy_lookback(strategy) * 3, 365))
    query_start = payload.start_date - warmup_days
    sessions = list(session.scalars(
        select(DailyIndicatorSnapshot.date)
        .where(DailyIndicatorSnapshot.security_id.in_(security_ids),
               DailyIndicatorSnapshot.date >= query_start,
               DailyIndicatorSnapshot.date <= payload.end_date)
        .distinct().order_by(DailyIndicatorSnapshot.date)
    ))
    sessions_in_period = [day for day in sessions if payload.start_date <= day <= payload.end_date]
    formation_dates = _rebalance_dates(sessions_in_period, payload.rebalance_frequency)
    prior_dates = [day for day in sessions if day < payload.start_date]
    if prior_dates:
        formation_dates.add(max(prior_dates))
    if not formation_dates:
        raise ValueError("No stored indicator data is available for the requested date range")

    benchmark = None
    if payload.benchmark_symbol:
        benchmark_security = session.scalar(
            select(Security).where(Security.symbol == payload.benchmark_symbol.strip().upper())
        )
        if benchmark_security is None:
            raise ValueError(f"Benchmark {payload.benchmark_symbol} is not in the security master")
        benchmark_rows = list(
            session.execute(
                select(HistoricalPrice.date, HistoricalPrice.open, HistoricalPrice.high,
                       HistoricalPrice.low, HistoricalPrice.close, HistoricalPrice.adjusted_close,
                       HistoricalPrice.volume)
                .where(
                    HistoricalPrice.security_id == benchmark_security.id,
                    HistoricalPrice.date >= query_start,
                    HistoricalPrice.date <= payload.end_date,
                )
                .order_by(HistoricalPrice.date)
            )
        )
        if benchmark_rows:
            benchmark_frame = _projected_price_frame(benchmark_rows)
            benchmark = benchmark_frame["adjusted_close"].where(
                benchmark_frame["adjusted_close"].notna(), benchmark_frame["close"]
            )
            # Feature frames use Python ``date`` indexes; align before relative-strength calculations.
            benchmark.index = [day.date() for day in benchmark.index]
        else:
            warnings.append(f"No stored prices for benchmark {payload.benchmark_symbol}.")

    # Pull the requested history window once, then calculate each symbol's signals
    # once. The former implementation repeated this query and indicator generation
    # for every rebalance date, which dominated multi-year backtest runtime.
    selected_by_date: dict[date, set[str]] = {}
    ranking_by_date: dict[date, list[dict]] = {}
    screen_symbols: set[str] = set()
    signal_rows = session.execute(
        select(HistoricalPrice.security_id, HistoricalPrice.date, HistoricalPrice.open,
               HistoricalPrice.high, HistoricalPrice.low, HistoricalPrice.close,
               HistoricalPrice.adjusted_close, HistoricalPrice.volume)
        .where(HistoricalPrice.security_id.in_(security_ids),
               HistoricalPrice.date >= query_start,
               HistoricalPrice.date <= payload.end_date)
        .order_by(HistoricalPrice.security_id, HistoricalPrice.date)
    ).yield_per(10_000)
    signal_maps: dict[str, tuple[pd.Series, pd.Series]] = {}
    ranking_factors_by_symbol: dict[str, dict[date, dict[str, float | None]]] = {}
    coverage_by_symbol: dict[str, tuple[date, date, int]] = {}
    indicator_engine = IndicatorEngine()
    try:
        for scanned, (security_id, rows) in enumerate(groupby(signal_rows, key=lambda row: row[0]), start=1):
            symbol = symbol_by_id.get(security_id)
            if symbol is None:
                continue
            screen_symbols.add(symbol)
            frame = _projected_price_frame(list(rows), security_id_first=True)
            frame.index = [day.date() for day in frame.index]
            if len(frame.index):
                coverage_by_symbol[symbol] = (frame.index[0], frame.index[-1], len(frame.index))
            signals = generate_signals(strategy, frame, benchmark)
            signal_maps[symbol] = (signals.entries, signals.exits)
            rsi = indicator_engine.calculate(frame, "RSI", {"period": 14})
            rsi_mean = rsi.rolling(20, min_periods=20).mean()
            rsi_std = rsi.rolling(20, min_periods=20).std(ddof=1).replace(0, np.nan)
            factors = {
                "rsi_zscore": (rsi - rsi_mean) / rsi_std,
                "historical_volatility": indicator_engine.calculate(frame, "HISTORICAL_VOLATILITY", {"period": 20}),
                "adx": indicator_engine.calculate(frame, "ADX", {"period": 14}),
            }
            try:
                factors["rs_20"] = indicator_engine.calculate(frame, "RS_20", {"period": 20}, benchmark)
                factors["rs_55"] = indicator_engine.calculate(frame, "RS_55", {"period": 55}, benchmark)
            except ValueError:
                # Without a benchmark, relative-strength components receive neutral scores.
                factors["rs_20"] = pd.Series(np.nan, index=frame.index)
                factors["rs_55"] = pd.Series(np.nan, index=frame.index)
            ranking_factors_by_symbol[symbol] = {
                day: {
                    name: (float(series.loc[day]) if day in series.index and pd.notna(series.loc[day]) else None)
                    for name, series in factors.items()
                }
                for day in formation_dates
            }
            if scanned % max(1, len(security_ids) // 40) == 0 or scanned == len(security_ids):
                report_progress(8 + int(25 * scanned / max(len(security_ids), 1)), "Calculating universe signals")
    finally:
        signal_rows.close()
    if not screen_symbols:
        raise ValueError("No stored daily prices are available for the requested universe and date range")
    report_progress(36, "Ranking rebalance candidates")
    no_prices = sorted(set(security_by_symbol) - screen_symbols)
    if no_prices:
        warnings.append(f"{len(no_prices)} universe securities have no stored daily prices.")
    if selection.mode == "point_in_time":
        allowed_by_date = {}
        for formation_date in formation_dates:
            members = session.scalars(
                select(Security.symbol)
                .join(IndexConstituent, IndexConstituent.security_id == Security.id)
                .where(
                    IndexConstituent.index_name == selection.name,
                    IndexConstituent.valid_from <= formation_date,
                    or_(IndexConstituent.valid_to.is_(None), IndexConstituent.valid_to >= formation_date),
                )
            )
            allowed_by_date[formation_date] = set(members) & screen_symbols
            if not allowed_by_date[formation_date]:
                warnings.append(f"No point-in-time members for {selection.name} at {formation_date}.")

    for formation_date in sorted(formation_dates):
        eligible = allowed_by_date.get(formation_date, screen_symbols) if allowed_by_date is not None else screen_symbols
        passing = {
            symbol for symbol in eligible
            if symbol in signal_maps
            and bool(signal_maps[symbol][0].get(formation_date, False))
            and not bool(signal_maps[symbol][1].get(formation_date, False))
        }
        factors = {
            symbol: ranking_factors_by_symbol.get(symbol, {}).get(formation_date, {})
            for symbol in passing
        }
        ranked = rank_candidates(factors, TOP_STOCK_COUNT)
        selected_by_date[formation_date] = {row["symbol"] for row in ranked}
        ranking_by_date[formation_date] = ranked

    selected_symbols = set().union(*selected_by_date.values()) if selected_by_date else set()
    if not selected_symbols:
        # Keep the run/calendar valid for a strategy that has no qualifying stocks.
        selected_symbols = {next(iter(screen_symbols))}
        warnings.append("No stocks matched the entry conditions; the portfolio remains in cash.")

    selected_ids = [security_by_symbol[symbol].id for symbol in selected_symbols]
    report_progress(40, "Loading selected stocks and indicators")
    snapshot_indicators = _default_snapshot_indicators(strategy)
    snapshot_columns = [
        DailyIndicatorSnapshot.security_id,
        DailyIndicatorSnapshot.date,
        DailyIndicatorSnapshot.open,
        DailyIndicatorSnapshot.high,
        DailyIndicatorSnapshot.low,
        DailyIndicatorSnapshot.close,
        DailyIndicatorSnapshot.adjusted_close,
        DailyIndicatorSnapshot.volume,
        *(getattr(DailyIndicatorSnapshot, name) for name in snapshot_indicators),
    ]
    selected_snapshots = session.execute(
        select(*snapshot_columns)
        .where(DailyIndicatorSnapshot.security_id.in_(selected_ids),
               DailyIndicatorSnapshot.date >= query_start,
               DailyIndicatorSnapshot.date <= payload.end_date)
        .order_by(DailyIndicatorSnapshot.security_id, DailyIndicatorSnapshot.date)
    ).yield_per(10_000)
    feature_frames: dict[str, pd.DataFrame] = {}
    indicator_values_by_symbol: dict[str, dict[str, pd.Series]] = {}
    try:
        for security_id, rows in groupby(selected_snapshots, key=lambda row: row[0]):
            symbol = symbol_by_id.get(security_id)
            if symbol is None:
                continue
            feature_frames[symbol], indicator_values_by_symbol[symbol] = _feature_frame(
                list(rows), snapshot_indicators
            )
            if (payload.benchmark_symbol or "").strip().upper() != "^NSEI":
                # Snapshots use ^NSEI as their default benchmark; custom benchmarks must be recalculated.
                indicator_values_by_symbol[symbol].pop("RELATIVE_STRENGTH", None)
                indicator_values_by_symbol[symbol].pop("RS_20", None)
                indicator_values_by_symbol[symbol].pop("RS_55", None)
    finally:
        selected_snapshots.close()
    price_rows = PriceRepository(session).iter_prices(selected_ids, query_start, payload.end_date)
    prices_by_symbol = {}
    try:
        for security_id, rows in groupby(price_rows, key=lambda row: row[0]):
            symbol = symbol_by_id.get(security_id)
            if symbol is not None:
                prices_by_symbol[symbol] = _projected_price_frame(list(rows), security_id_first=True)
    finally:
        price_rows.close()
    if not prices_by_symbol:
        raise ValueError("No stored daily prices for stocks selected at rebalance dates")

    action_rows = session.scalars(
        select(CorporateAction).where(
            CorporateAction.security_id.in_(selected_ids),
            CorporateAction.date >= query_start,
            CorporateAction.date <= payload.end_date,
        ).order_by(CorporateAction.security_id, CorporateAction.date)
    )
    actions_by_symbol: dict[str, list[CorporateActionEvent]] = {}
    for action in action_rows:
        symbol = symbol_by_id.get(action.security_id)
        if symbol is not None:
            actions_by_symbol.setdefault(symbol, []).append(
                CorporateActionEvent(action.date, action.action_type, float(action.amount))
            )

    if run is None:
        run = BacktestRun(
            strategy_id=strategy_row.id,
            universe=selection.name,
            start_date=payload.start_date,
            end_date=payload.end_date,
            rebalance_frequency=payload.rebalance_frequency,
            initial_capital=Decimal(str(payload.initial_capital)),
            execution_parameters=payload.model_dump(mode="json"),
            status="running",
        )
        session.add(run)
        session.commit()
        session.refresh(run)
    # Release the read transaction before CPU-heavy signal generation and simulation.
    session.commit()
    try:
        report_progress(47, "Starting portfolio simulation")

        def simulation_progress(done: int, total: int) -> None:
            report_progress(47 + int(46 * done / max(total, 1)), "Simulating portfolio")

        output = run_backtest(
            strategy,
            prices_by_symbol,
            payload,
            benchmark_close=benchmark,
            actions_by_symbol=actions_by_symbol,
            prices_split_adjusted=payload.prices_split_adjusted,
            universe_by_date=allowed_by_date,
            persist_daily_positions=payload.persist_daily_positions,
            indicator_values_by_symbol={
                symbol: pd.DataFrame(indicator_values_by_symbol[symbol]).set_axis(
                    [day.date() if hasattr(day, "date") else day
                     for day in pd.DataFrame(indicator_values_by_symbol[symbol]).index]
                )
                for symbol in prices_by_symbol if symbol in indicator_values_by_symbol
            },
            selected_by_date=selected_by_date,
            rebalance_dates_override=formation_dates,
            calendar_override=[day for day in sessions if payload.start_date <= day <= payload.end_date],
            progress_callback=simulation_progress,
        )
        warnings.extend(output.warnings)
        if (payload.end_date - payload.start_date).days < 365 * 3:
            warnings.append("Short backtest window: results may not cover enough market regimes.")
        if output.metrics["total_trades"] < 30:
            warnings.append("Fewer than 30 trades were generated; performance statistics may be unstable.")
        if output.metrics["maximum_drawdown"] is not None and output.metrics["maximum_drawdown"] <= -0.5:
            warnings.append("The backtest experienced a drawdown of 50% or more.")
        if not payload.benchmark_symbol:
            warnings.append("No benchmark was selected; relative-strength ranking uses neutral values.")
        if selection.mode == "point_in_time":
            imported_index = session.scalar(
                select(IndexConstituent.id).where(IndexConstituent.index_name == selection.name).limit(1)
            )
            if imported_index is None:
                warnings.append(f"No point-in-time history is imported for index {selection.name}.")

        report_progress(95, "Saving metrics, trades, and equity curve")
        strategy_snapshot = strategy_row.configuration_json
        strategy_fingerprint = hashlib.sha256(
            json.dumps(strategy_snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        coverage_dates = [date_range for date_range, _, _ in coverage_by_symbol.values()]
        coverage_last_dates = [last_date for _, last_date, _ in coverage_by_symbol.values()]
        run.execution_parameters = {
            **payload.model_dump(mode="json"),
            "preflight_snapshot": run.execution_parameters.get("preflight_snapshot", {}),
            "strategy_snapshot": strategy_snapshot,
            "strategy_fingerprint": strategy_fingerprint,
            "engine_version": "0.4.0",
            "dataset_snapshot": {
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "source": "historical_prices",
                "universe_symbol_count": len(security_by_symbol),
                "symbols_with_prices": len(coverage_by_symbol),
                "price_rows_loaded": sum(row_count for _, _, row_count in coverage_by_symbol.values()),
                "first_price_date": min(coverage_dates).isoformat() if coverage_dates else None,
                "last_price_date": max(coverage_last_dates).isoformat() if coverage_last_dates else None,
            },
            "portfolio_ranking": {
                "method": "cross_sectional_percentile",
                "top_n": TOP_STOCK_COUNT,
                "factor_weights": SCORE_WEIGHTS,
                "rsi_zscore_window": 20,
                "volatility_direction": "lower_is_better",
                "relative_strength_benchmark": payload.benchmark_symbol or "^NSEI",
                "rerank_on_each_rebalance": True,
            },
            "universe_mode": selection.mode,
            "universe_version": selection.version,
            "universe_completeness": selection.completeness,
            "survivorship_biased": selection.survivorship_biased,
            "data_warnings": sorted(set(warnings)),
            "rebalance_selections": {
                day.isoformat(): sorted(symbols) for day, symbols in sorted(selected_by_date.items())
            },
            "rebalance_scores": {
                day.isoformat(): {
                    "candidate_count": sum(
                        1 for symbol in (allowed_by_date.get(day, screen_symbols) if allowed_by_date is not None else screen_symbols)
                        if symbol in signal_maps and bool(signal_maps[symbol][0].get(day, False))
                        and not bool(signal_maps[symbol][1].get(day, False))
                    ),
                    "top_n": TOP_STOCK_COUNT,
                    "weights": SCORE_WEIGHTS,
                    "selected": ranking_by_date.get(day, []),
                }
                for day in sorted(formation_dates)
            },
        }
        run.status = "completed"
        run.progress = 100
        run.phase = "Completed"
        run.finished_at = datetime.now(timezone.utc)

        session.add(BacktestMetric(
            backtest_run_id=run.id,
            cagr=_as_decimal(output.metrics["cagr"]),
            sharpe=_as_decimal(output.metrics["sharpe"]),
            sortino=_as_decimal(output.metrics["sortino"]),
            maximum_drawdown=_as_decimal(output.metrics["maximum_drawdown"]),
            calmar=_as_decimal(output.metrics["calmar"]),
            volatility=_as_decimal(output.metrics["volatility"]),
            win_rate=_as_decimal(output.metrics["win_rate"]),
            profit_factor=_as_decimal(output.metrics["profit_factor"]),
            turnover=_as_decimal(output.metrics["turnover"]),
            total_trades=output.metrics["total_trades"],
            total_return=_as_decimal(output.metrics["total_return"]),
        ))
        for day, row in output.equity_curve.iterrows():
            session.add(DailyPortfolioReturn(
                backtest_run_id=run.id, date=day,
                portfolio_return=_as_decimal(row["portfolio_return"]) or Decimal(0),
                benchmark_return=_as_decimal(row["benchmark_return"]),
                portfolio_value=Decimal(str(float(row["portfolio_value"]))),
                benchmark_value=_as_decimal(row["benchmark_value"]),
                drawdown=Decimal(str(float(row["drawdown"]))),
            ))
        for row in output.positions.to_dict(orient="records"):
            security = security_by_symbol[row["symbol"]]
            session.add(PortfolioPosition(
                backtest_run_id=run.id, date=row["date"], security_id=security.id,
                quantity=Decimal(str(row["quantity"])), entry_price=Decimal(str(row["entry_price"])),
                market_value=Decimal(str(row["market_value"])),
                portfolio_weight=Decimal(str(row["portfolio_weight"])),
            ))
        for row in output.trades.to_dict(orient="records"):
            session.add(Trade(
                backtest_run_id=run.id, security_id=security_by_symbol[row["symbol"]].id,
                trade_date=row["date"], side=row["side"], reason=row["reason"],
                quantity=Decimal(str(row["quantity"])), reference_price=Decimal(str(row["reference_price"])),
                execution_price=Decimal(str(row["execution_price"])),
                gross_notional=Decimal(str(row["gross_notional"])),
                total_costs=Decimal(str(row["total_costs"])),
                realized_pnl=_as_decimal(row["realized_pnl"]),
                cost_breakdown={key: float(value) for key, value in row["cost_breakdown"].items()},
            ))
        session.commit()
        session.refresh(run)
        return run, sorted(set(warnings))
    except Exception as exc:
        session.rollback()
        failed = session.get(BacktestRun, run.id)
        if failed is not None and failed.status != "cancelled":
            failed.status = "failed"
            failed.progress = 100
            failed.phase = "Failed"
            failed.error_message = str(exc)[:2000]
            failed.finished_at = datetime.now(timezone.utc)
            session.commit()
        raise
