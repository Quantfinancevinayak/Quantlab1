"""Load persisted research inputs, execute a backtest, and save immutable outputs."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    BacktestMetric, BacktestRun, CorporateAction, DailyPortfolioReturn,
    HistoricalPrice, IndexConstituent, PortfolioPosition, Security, Strategy, Trade,
)
from app.research.backtest import CorporateActionEvent, _rebalance_dates, run_backtest
from app.research.indicators import INDICATORS, required_lookback
from app.schemas.backtest import BacktestRequest
from app.schemas.strategy import IndicatorOperand, StrategyDefinition
from app.services.universe_service import resolve_universe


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


def _frame(rows: list[HistoricalPrice]) -> pd.DataFrame:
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


def _as_decimal(value: float | None) -> Decimal | None:
    if value is None or not np.isfinite(value):
        return None
    return Decimal(str(float(value)))


def run_and_persist_backtest(session: Session, payload: BacktestRequest) -> tuple[BacktestRun, list[str]]:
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

    warmup_days = timedelta(days=max(_strategy_lookback(strategy) * 2, 30))
    query_start = payload.start_date - warmup_days
    security_ids = [security.id for security in security_by_symbol.values()]
    price_rows = list(
        session.scalars(
            select(HistoricalPrice)
            .where(
                HistoricalPrice.security_id.in_(security_ids),
                HistoricalPrice.date >= query_start,
                HistoricalPrice.date <= payload.end_date,
            )
            .order_by(HistoricalPrice.security_id, HistoricalPrice.date)
        )
    )
    grouped: dict[int, list[HistoricalPrice]] = {}
    for row in price_rows:
        grouped.setdefault(row.security_id, []).append(row)
    prices_by_symbol = {
        symbol: _frame(grouped[security.id])
        for symbol, security in security_by_symbol.items()
        if security.id in grouped
    }
    if not prices_by_symbol:
        raise ValueError("No daily price rows are available for the selected universe and date range")
    no_prices = sorted(set(security_by_symbol) - set(prices_by_symbol))
    if no_prices:
        warnings.append(f"{len(no_prices)} universe securities have no stored prices in the requested period.")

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
        else:
            warnings.append(f"No stored prices for benchmark {payload.benchmark_symbol}.")

    actions_by_symbol: dict[str, list[CorporateActionEvent]] = {}
    for security_id, symbol in ((security.id, security.symbol) for security in security_by_symbol.values()):
        action_rows = session.scalars(
            select(CorporateAction).where(
                CorporateAction.security_id == security_id,
                CorporateAction.date >= query_start,
            )
        )
        actions_by_symbol[symbol] = [
            CorporateActionEvent(row.date, row.action_type, float(row.amount)) for row in action_rows
        ]

    if selection.mode == "point_in_time":
        sessions = sorted(set().union(*(
            set(frame.index.date[(frame.index.date >= payload.start_date) & (frame.index.date <= payload.end_date)])
            for frame in prices_by_symbol.values()
        )))
        formation_dates = _rebalance_dates(sessions, payload.rebalance_frequency)
        prior_dates = [
            day for frame in prices_by_symbol.values() for day in frame.index.date
            if day < payload.start_date
        ]
        if prior_dates:
            formation_dates.add(max(prior_dates))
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
            allowed_by_date[formation_date] = set(members) & set(prices_by_symbol)
            if not allowed_by_date[formation_date]:
                warnings.append(f"No point-in-time members for {selection.name} at {formation_date}.")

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
    try:
        output = run_backtest(
            strategy,
            prices_by_symbol,
            payload,
            benchmark_close=benchmark,
            actions_by_symbol=actions_by_symbol,
            prices_split_adjusted=payload.prices_split_adjusted,
            universe_by_date=allowed_by_date,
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
