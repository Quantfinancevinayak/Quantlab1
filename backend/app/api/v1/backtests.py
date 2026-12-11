from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.models import (BacktestMetric, BacktestRun, DailyPortfolioReturn, HistoricalPrice,
                        IndexConstituent, PortfolioPosition, Security, Strategy, Trade)
from app.schemas.backtest import BacktestPreflightRequest, BacktestRequest, MonteCarloRequest
from app.schemas.strategy import StrategyDefinition
from app.research.monte_carlo import block_bootstrap_projection
from app.services.universe_service import resolve_universe

router = APIRouter(prefix="/api/v1/backtests", tags=["backtests"])


def _run_summary(row: BacktestRun) -> dict:
    now = datetime.now(timezone.utc)
    elapsed_end = row.finished_at or now
    runtime_seconds = max(0, int((elapsed_end - row.started_at).total_seconds())) if row.started_at else None
    return {"id": row.id, "strategy_id": row.strategy_id, "status": row.status,
            "progress": row.progress, "phase": row.phase,
            "started_at": row.started_at.isoformat() if row.started_at else None,
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "runtime_seconds": runtime_seconds,
            "cancel_requested": row.cancel_requested_at is not None,
            "universe": row.universe, "start_date": row.start_date.isoformat(),
            "end_date": row.end_date.isoformat(), "rebalance_frequency": row.rebalance_frequency,
            "error_message": row.error_message}


@router.post("/preflight")
def preflight(payload: BacktestPreflightRequest, db: Session = Depends(get_db)) -> dict:
    if payload.universe.mode == "point_in_time":
        requested_symbols = set(db.scalars(
            select(Security.symbol).join(
                IndexConstituent, IndexConstituent.security_id == Security.id
            ).where(
                IndexConstituent.index_name == payload.universe.name,
                IndexConstituent.valid_from <= payload.end_date,
                or_(IndexConstituent.valid_to.is_(None), IndexConstituent.valid_to >= payload.start_date),
            )
        ))
    else:
        requested_symbols = set(resolve_universe(payload.universe).symbols)

    coverage_rows = db.execute(
        select(
            Security.symbol,
            func.min(HistoricalPrice.date),
            func.max(HistoricalPrice.date),
            func.sum(case((HistoricalPrice.date.between(payload.start_date, payload.end_date), 1), else_=0)),
            func.count(HistoricalPrice.id),
        )
        .select_from(Security)
        .outerjoin(HistoricalPrice, HistoricalPrice.security_id == Security.id)
        .where(Security.symbol.in_(requested_symbols))
        .group_by(Security.symbol)
    ).all() if requested_symbols else []
    by_symbol = {
        symbol: (first, last, int(in_range or 0), int(total or 0))
        for symbol, first, last, in_range, total in coverage_rows
    }
    available = {symbol for symbol, (_, _, in_range, _) in by_symbol.items() if in_range > 0}
    missing = sorted(requested_symbols - available)
    fully_spanning = {
        symbol for symbol, (first, last, _, _) in by_symbol.items()
        if symbol in available and first is not None and last is not None
        and first <= payload.start_date + timedelta(days=45)
        and last >= payload.end_date - timedelta(days=45)
    }
    price_rows = sum(in_range for _, _, in_range, _ in by_symbol.values())
    ambiguous = sorted(db.scalars(
        select(Security.symbol)
        .where(Security.symbol.in_(requested_symbols))
        .group_by(Security.symbol)
        .having(func.count(Security.id) > 1)
    )) if requested_symbols else []

    benchmark = (payload.benchmark_symbol or "").strip().upper()
    benchmark_available = False
    if benchmark:
        benchmark_available = bool(db.scalar(
            select(func.count(HistoricalPrice.id))
            .join(Security, Security.id == HistoricalPrice.security_id)
            .where(Security.symbol == benchmark,
                   HistoricalPrice.date >= payload.start_date,
                   HistoricalPrice.date <= payload.end_date)
        ) or 0)

    years = max((payload.end_date - payload.start_date).days / 365.25, 0.1)
    estimate_seconds = max(15, int(5 + price_rows * 0.00005 + len(available) * years * 0.05))
    warnings = []
    if missing:
        warnings.append(f"{len(missing)} of {len(requested_symbols)} requested stocks have no prices in this period.")
    if ambiguous:
        warnings.append(f"{len(ambiguous)} ticker symbols map to multiple exchanges and cannot be used unambiguously.")
    if not available:
        warnings.append("No requested stock has stored prices in this date range.")
    if available and len(fully_spanning) < len(available):
        warnings.append(f"{len(available) - len(fully_spanning)} stocks have only partial date-span coverage.")
    if payload.universe.survivorship_biased:
        warnings.append("This universe uses current membership, which can introduce survivorship bias.")
    if payload.universe.completeness == "incomplete_user_seed":
        warnings.append("The supplied Nifty 500 seed is incomplete.")
    if benchmark and not benchmark_available:
        warnings.append(f"Benchmark {benchmark} has no stored prices for this period.")
    if years < 3:
        warnings.append("This short history may not include enough market regimes for robust conclusions.")
    return {
        "requested_symbols": len(requested_symbols),
        "symbols_with_prices": len(available),
        "symbols_with_full_date_span": len(fully_spanning),
        "missing_symbols": missing[:50],
        "missing_symbol_count": len(missing),
        "missing_symbols_truncated": len(missing) > 50,
        "ambiguous_symbols": ambiguous[:50],
        "price_rows": price_rows,
        "coverage_percent": round(100 * len(available) / len(requested_symbols), 1) if requested_symbols else 0,
        "first_available_date": min((first for first, _, _, _ in by_symbol.values() if first), default=None).isoformat()
        if any(first for first, _, _, _ in by_symbol.values()) else None,
        "last_available_date": max((last for _, last, _, _ in by_symbol.values() if last), default=None).isoformat()
        if any(last for _, last, _, _ in by_symbol.values()) else None,
        "benchmark_symbol": benchmark or None,
        "benchmark_available": benchmark_available if benchmark else None,
        "runtime_estimate_seconds": estimate_seconds,
        "runtime_estimate_range_seconds": [max(10, int(estimate_seconds * 0.7)), int(estimate_seconds * 1.5)],
        "warnings": warnings,
    }


@router.post("/run", status_code=202)
def run(payload: BacktestRequest, db: Session = Depends(get_db)) -> dict:
    strategy = db.get(Strategy, payload.strategy_id)
    if strategy is None:
        raise HTTPException(404, "Strategy not found")
    strategy_definition = StrategyDefinition.model_validate(strategy.configuration_json)
    readiness = preflight(BacktestPreflightRequest(
        universe=strategy_definition.universe,
        start_date=payload.start_date,
        end_date=payload.end_date,
        rebalance_frequency=payload.rebalance_frequency,
        benchmark_symbol=payload.benchmark_symbol,
    ), db)
    if not readiness["price_rows"]:
        raise HTTPException(422, "No requested stocks have stored prices in this date range")
    if readiness["ambiguous_symbols"]:
        raise HTTPException(422, f"Ticker symbols map to multiple exchanges: {', '.join(readiness['ambiguous_symbols'][:10])}")
    universe = strategy_definition.universe.name
    row = BacktestRun(
        strategy_id=strategy.id, universe=universe, start_date=payload.start_date,
        end_date=payload.end_date, rebalance_frequency=payload.rebalance_frequency,
        initial_capital=payload.initial_capital,
        execution_parameters={**payload.model_dump(mode="json"), "preflight_snapshot": readiness},
        status="queued", progress=0, phase="queued",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"backtest_run_id": row.id, "status": row.status, "universe": row.universe,
            "run_id": row.id,
            "data_warnings": []}


@router.get("")
def list_runs(limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
              db: Session = Depends(get_db)) -> list[dict]:
    return [_run_summary(row) for row in db.scalars(
        select(BacktestRun).order_by(BacktestRun.id.desc()).offset(offset).limit(limit))]


def _get_run(db: Session, run_id: int) -> BacktestRun:
    row = db.get(BacktestRun, run_id)
    if row is None:
        raise HTTPException(404, "Backtest not found")
    return row


@router.get("/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db)) -> dict:
    row = _get_run(db, run_id)
    result = _run_summary(row)
    parameters = row.execution_parameters or {}
    queue_wait_seconds = (
        max(0, int((row.started_at - row.created_at).total_seconds())) if row.started_at else None
    )
    result.update({"initial_capital": float(row.initial_capital),
                   "queue_wait_seconds": queue_wait_seconds,
                   "data_warnings": parameters.get("data_warnings") or
                       parameters.get("preflight_snapshot", {}).get("warnings", []),
                   "execution_metadata": {
                       key: parameters[key]
                       for key in ("strategy_snapshot", "strategy_fingerprint", "engine_version",
                                   "dataset_snapshot", "portfolio_ranking", "universe_mode",
                                   "universe_version", "universe_completeness", "survivorship_biased",
                                   "preflight_snapshot")
                       if key in parameters
                   },
                   "execution_settings": {
                       key: parameters[key]
                       for key in ("initial_capital", "rebalance_frequency", "allocation_method",
                                   "maximum_holdings", "maximum_stock_weight", "cash_allocation",
                                   "volatility_lookback", "benchmark_symbol", "prices_split_adjusted",
                                   "liquidate_at_end", "transaction_costs")
                       if key in parameters
                   }})
    return result


@router.post("/{run_id}/cancel")
def cancel_run(run_id: int, db: Session = Depends(get_db)) -> dict:
    row = _get_run(db, run_id)
    if row.status in {"completed", "failed", "cancelled"}:
        return {"id": row.id, "status": row.status, "phase": row.phase}
    now = datetime.now(timezone.utc)
    if row.status == "queued":
        row.status = "cancelled"
        row.phase = "Cancelled"
        row.finished_at = now
    else:
        row.phase = "Cancelling"
        row.cancel_requested_at = now
    db.commit()
    return {"id": row.id, "status": row.status, "phase": row.phase}


@router.get("/{run_id}/selections")
def get_selections(run_id: int, limit: int = Query(default=100, ge=1, le=500),
                   offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)) -> dict:
    row = _get_run(db, run_id)
    selections = row.execution_parameters.get("rebalance_selections", {})
    entries = sorted(selections.items())
    return {"items": entries[offset:offset + limit], "total": len(entries),
            "limit": limit, "offset": offset}


def _metric_dict(metric: BacktestMetric) -> dict:
    keys = ("cagr", "sharpe", "sortino", "maximum_drawdown", "calmar", "volatility",
            "win_rate", "profit_factor", "turnover", "total_return")
    return {**{key: float(getattr(metric, key)) if getattr(metric, key) is not None else None for key in keys},
            "total_trades": metric.total_trades}


@router.get("/{run_id}/metrics")
def get_metrics(run_id: int, db: Session = Depends(get_db)) -> dict:
    _get_run(db, run_id)
    metric = db.scalar(select(BacktestMetric).where(BacktestMetric.backtest_run_id == run_id))
    if metric is None:
        return {}
    return _metric_dict(metric)


@router.post("/{run_id}/monte-carlo")
def monte_carlo(run_id: int, payload: MonteCarloRequest, db: Session = Depends(get_db)) -> dict:
    run = _get_run(db, run_id)
    if run.status != "completed":
        raise HTTPException(409, "Monte Carlo is available after a backtest completes")
    rows = db.execute(
        select(DailyPortfolioReturn.portfolio_return, DailyPortfolioReturn.portfolio_value)
        .where(DailyPortfolioReturn.backtest_run_id == run_id)
        .order_by(DailyPortfolioReturn.date)
    ).all()
    if len(rows) < 2:
        raise HTTPException(422, "At least two saved daily returns are required")
    history = [float(row.portfolio_return) for row in rows]
    block_length = min(payload.block_length or 20, len(history))
    try:
        result = block_bootstrap_projection(
            history,
            float(rows[-1].portfolio_value),
            simulations=payload.simulations,
            horizon_days=payload.horizon_days,
            block_length=block_length,
            seed=payload.seed,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"backtest_run_id": run_id, **result}


@router.get("/{run_id}/equity-curve")
def get_equity_curve(run_id: int, limit: int = Query(default=2000, ge=1, le=10000),
                     offset: int = Query(default=0, ge=0),
                     max_points: int = Query(default=1500, ge=1, le=2000),
                     db: Session = Depends(get_db)) -> dict:
    _get_run(db, run_id)
    base = select(DailyPortfolioReturn).where(DailyPortfolioReturn.backtest_run_id == run_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    page_total = max(0, min(limit, total - offset))
    stride = max(1, (page_total + max_points - 1) // max_points)
    numbered = select(DailyPortfolioReturn, func.row_number().over(
        order_by=DailyPortfolioReturn.date).label("row_num")).where(
            DailyPortfolioReturn.backtest_run_id == run_id).order_by(DailyPortfolioReturn.date)
    rows = db.execute(numbered.offset(offset).limit(limit)).all()
    sampled_rows = [row for index, (row, _) in enumerate(rows) if index % stride == 0]
    if rows and (not sampled_rows or sampled_rows[-1] is not rows[-1][0]):
        if len(sampled_rows) >= max_points:
            sampled_rows[-1] = rows[-1][0]
        else:
            sampled_rows.append(rows[-1][0])
    sampled = sampled_rows[:max_points]
    return {"items": [{"date": row.date.isoformat(), "portfolio_return": float(row.portfolio_return),
             "benchmark_return": float(row.benchmark_return) if row.benchmark_return is not None else None,
             "portfolio_value": float(row.portfolio_value),
             "benchmark_value": float(row.benchmark_value) if row.benchmark_value is not None else None,
             "drawdown": float(row.drawdown)} for row in sampled], "total": total,
            "limit": limit, "offset": offset, "sampled": stride > 1}


@router.get("/{run_id}/drawdown")
def get_drawdown(run_id: int, limit: int = Query(default=2000, ge=1, le=10000),
                 offset: int = Query(default=0, ge=0),
                 max_points: int = Query(default=1500, ge=1, le=2000),
                 db: Session = Depends(get_db)) -> dict:
    _get_run(db, run_id)
    base = select(DailyPortfolioReturn).where(DailyPortfolioReturn.backtest_run_id == run_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    page_total = max(0, min(limit, total - offset))
    stride = max(1, (page_total + max_points - 1) // max_points)
    numbered = select(DailyPortfolioReturn.date, DailyPortfolioReturn.drawdown,
        func.row_number().over(order_by=DailyPortfolioReturn.date).label("row_num"))\
        .where(DailyPortfolioReturn.backtest_run_id == run_id).order_by(DailyPortfolioReturn.date)
    rows = db.execute(numbered.offset(offset).limit(limit)).all()
    sampled_rows = [row for index, row in enumerate(rows) if index % stride == 0]
    if rows and (not sampled_rows or sampled_rows[-1] is not rows[-1]):
        if len(sampled_rows) >= max_points:
            sampled_rows[-1] = rows[-1]
        else:
            sampled_rows.append(rows[-1])
    items = [{"date": row.date.isoformat(), "drawdown": float(row.drawdown)} for row in sampled_rows[:max_points]]
    return {"items": items, "total": total, "limit": limit, "offset": offset, "sampled": stride > 1}


@router.get("/{run_id}/trades")
def get_trades(run_id: int, page: int = Query(default=1, ge=1),
               page_size: int = Query(default=100, ge=1, le=1000),
               limit: int | None = Query(default=None, ge=1, le=1000),
               offset: int | None = Query(default=None, ge=0),
               side: Literal["BUY", "SELL"] | None = None,
               symbol: str | None = Query(default=None, max_length=32),
               db: Session = Depends(get_db)) -> dict:
    _get_run(db, run_id)
    actual_limit = limit or page_size
    actual_offset = offset if offset is not None else (page - 1) * actual_limit
    filters = [Trade.backtest_run_id == run_id]
    if side:
        filters.append(Trade.side == side)
    if symbol and symbol.strip():
        filters.append(Security.symbol.ilike(f"%{symbol.strip()}%"))
    total = db.scalar(
        select(func.count()).select_from(Trade).join(Security, Security.id == Trade.security_id)
        .where(*filters)
    ) or 0
    rows = db.execute(select(Trade, Security.symbol).join(Security, Security.id == Trade.security_id)
        .where(*filters).order_by(Trade.trade_date, Trade.id)
        .offset(actual_offset).limit(actual_limit)).all()
    return {"items": [{"date": trade.trade_date.isoformat(), "symbol": symbol, "side": trade.side,
        "reason": trade.reason, "quantity": float(trade.quantity),
        "reference_price": float(trade.reference_price), "execution_price": float(trade.execution_price),
        "gross_notional": float(trade.gross_notional), "total_costs": float(trade.total_costs),
        "realized_pnl": float(trade.realized_pnl) if trade.realized_pnl is not None else None}
        for trade, symbol in rows], "total": total, "page": page, "page_size": actual_limit,
        "limit": actual_limit, "offset": actual_offset}


@router.get("/{run_id}/positions")
def get_positions(run_id: int, date: date, db: Session = Depends(get_db)) -> dict:
    _get_run(db, run_id)
    rows = db.execute(select(PortfolioPosition, Security.symbol)
        .join(Security, Security.id == PortfolioPosition.security_id)
        .where(PortfolioPosition.backtest_run_id == run_id, PortfolioPosition.date == date)
        .order_by(Security.symbol)).all()
    return {"date": date.isoformat(), "items": [{
        "symbol": symbol, "quantity": float(position.quantity),
        "market_value": float(position.market_value),
        "weight": float(position.portfolio_weight),
    } for position, symbol in rows]}
