"""Load persisted research inputs, execute a backtest, and save immutable outputs."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import groupby

import numpy as np
import pandas as pd
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    BacktestMetric, BacktestRun, CorporateAction, DailyIndicatorSnapshot, DailyPortfolioReturn,
    HistoricalPrice, IndexConstituent, PortfolioPosition, Security, Strategy, Trade,
)
from app.research.backtest import CorporateActionEvent, _rebalance_dates, run_backtest
from app.research.indicators import INDICATORS, required_lookback
from app.research.signals import generate_signals
from app.schemas.backtest import BacktestRequest
from app.schemas.strategy import IndicatorOperand, StrategyDefinition
from app.services.universe_service import resolve_universe
from app.services.indicator_snapshots import rebuild_indicator_snapshots
from app.repositories.prices import PriceRepository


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


def _frame(rows: list) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "open": float(row.open) if row.open is not None else np.nan,
                "high": float(row.high) if row.high is not None else np.nan,
                "low": float(row.low) if row.low is not None else np.nan,
                "close": float(row.close) if row.close is not None else np.nan,
                "adjusted_close": float(row.adjusted_close) if row.adjusted_close is not None else np.nan,
                "volume": float(row.volume) if row.volume is not None else np.nan,
            }
            for row in rows
        ],
        index=pd.to_datetime([row.date for row in rows]),
    )


def _feature_frame(rows: list) -> tuple[pd.DataFrame, dict[str, pd.Series]]:
    dates = [row.date for row in rows]
    frame = pd.DataFrame(
        [{field: getattr(row, field) for field in
          ("open", "high", "low", "close", "adjusted_close", "volume")} for row in rows],
        index=dates,
    ).apply(pd.to_numeric, errors="coerce")
    indicators = {
        name: pd.Series([getattr(row, name.lower()) for row in rows], index=dates, dtype=float)
        for name in INDICATORS
    }
    return frame, indicators


def _as_decimal(value: float | None) -> Decimal | None:
    if value is None or not np.isfinite(value):
        return None
    return Decimal(str(float(value)))


def run_and_persist_backtest(
    session: Session, payload: BacktestRequest, run: BacktestRun | None = None
) -> tuple[BacktestRun, list[str]]:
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
    warnings = []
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
            session.scalars(
                select(HistoricalPrice)
                .where(
                    HistoricalPrice.security_id == benchmark_security.id,
                    HistoricalPrice.date >= query_start,
                    HistoricalPrice.date <= payload.end_date,
                )
                .order_by(HistoricalPrice.date)
            )
        )
        if benchmark_rows:
            benchmark_frame = _frame(benchmark_rows)
            benchmark = benchmark_frame["adjusted_close"].where(
                benchmark_frame["adjusted_close"].notna(), benchmark_frame["close"]
            )
            # Feature frames use Python ``date`` indexes; align before relative-strength calculations.
            benchmark.index = [day.date() for day in benchmark.index]
        else:
            warnings.append(f"No stored prices for benchmark {payload.benchmark_symbol}.")

    # Evaluate the strategy on complete, date-bounded price histories. Loading only formation
    # dates makes rolling indicators and custom parameters incorrect (and breaks crosses).
    screen_rows = session.execute(
        select(HistoricalPrice.security_id, HistoricalPrice.date, HistoricalPrice.open,
               HistoricalPrice.high, HistoricalPrice.low, HistoricalPrice.close,
               HistoricalPrice.adjusted_close, HistoricalPrice.volume)
        .where(HistoricalPrice.security_id.in_(security_ids), HistoricalPrice.date >= query_start,
               HistoricalPrice.date <= payload.end_date)
        .order_by(HistoricalPrice.security_id, HistoricalPrice.date)
    ).yield_per(10_000)
    screen_signals = {}
    screen_symbols = set()
    try:
        for security_id, rows in groupby(screen_rows, key=lambda row: row.security_id):
            symbol = symbol_by_id.get(security_id)
            if symbol is None:
                continue
            frame = _frame(list(rows))
            frame.index = [day.date() for day in frame.index]
            screen_signals[symbol] = generate_signals(strategy, frame, benchmark)
            screen_symbols.add(symbol)
    finally:
        screen_rows.close()
    if not screen_signals:
        raise ValueError("No stored daily prices are available for the requested universe and date range")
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

    selected_by_date: dict[date, set[str]] = {}
    for formation_date in formation_dates:
        eligible = allowed_by_date.get(formation_date, screen_symbols) if allowed_by_date is not None else screen_symbols
        selected_by_date[formation_date] = {
            symbol for symbol in eligible
            if symbol in screen_signals
            and formation_date in screen_signals[symbol].entries.index
            and bool(screen_signals[symbol].entries.loc[formation_date])
            and not bool(screen_signals[symbol].exits.loc[formation_date])
        }
    selected_symbols = set().union(*selected_by_date.values()) if selected_by_date else set()
    if not selected_symbols:
        # Keep the run/calendar valid for a strategy that has no qualifying stocks.
        selected_symbols = {next(iter(screen_symbols))}
        warnings.append("No stocks matched the entry conditions; the portfolio remains in cash.")

    selected_ids = [security_by_symbol[symbol].id for symbol in selected_symbols]
    selected_snapshots = session.scalars(
        select(DailyIndicatorSnapshot)
        .where(DailyIndicatorSnapshot.security_id.in_(selected_ids),
               DailyIndicatorSnapshot.date >= query_start,
               DailyIndicatorSnapshot.date <= payload.end_date)
        .order_by(DailyIndicatorSnapshot.security_id, DailyIndicatorSnapshot.date)
    ).all()
    rows_by_symbol: dict[str, list] = {}
    for snapshot in selected_snapshots:
        symbol = symbol_by_id.get(snapshot.security_id)
        if symbol is not None:
            rows_by_symbol.setdefault(symbol, []).append(snapshot)
    feature_frames: dict[str, pd.DataFrame] = {}
    indicator_values_by_symbol: dict[str, dict[str, pd.Series]] = {}
    for symbol, rows in rows_by_symbol.items():
        feature_frames[symbol], indicator_values_by_symbol[symbol] = _feature_frame(rows)
        if (payload.benchmark_symbol or "").strip().upper() != "^NSEI":
            # Snapshots use ^NSEI as their default benchmark; custom benchmarks must be recalculated.
            indicator_values_by_symbol[symbol].pop("RELATIVE_STRENGTH", None)
    price_rows = PriceRepository(session).iter_prices(selected_ids, query_start, payload.end_date)
    prices_by_symbol = {}
    try:
        for security_id, rows in groupby(price_rows, key=lambda row: row.security_id):
            symbol = symbol_by_id.get(security_id)
            if symbol is not None:
                prices_by_symbol[symbol] = _frame(list(rows))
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
        )
        warnings.extend(output.warnings)
        if selection.mode == "point_in_time":
            imported_index = session.scalar(
                select(IndexConstituent.id).where(IndexConstituent.index_name == selection.name).limit(1)
            )
            if imported_index is None:
                warnings.append(f"No point-in-time history is imported for index {selection.name}.")

        run.execution_parameters = {
            **payload.model_dump(mode="json"),
            "universe_mode": selection.mode,
            "universe_version": selection.version,
            "universe_completeness": selection.completeness,
            "survivorship_biased": selection.survivorship_biased,
            "data_warnings": sorted(set(warnings)),
            "rebalance_selections": {
                day.isoformat(): sorted(symbols) for day, symbols in sorted(selected_by_date.items())
            },
        }
        run.status = "completed"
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
        if failed is not None:
            failed.status = "failed"
            failed.error_message = str(exc)[:2000]
            failed.finished_at = datetime.now(timezone.utc)
            session.commit()
        raise
