from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.models import (BacktestMetric, BacktestRun, DailyPortfolioReturn,
                        PortfolioPosition, Security, Strategy, Trade)
from app.schemas.backtest import BacktestRequest

router = APIRouter(prefix="/api/v1/backtests", tags=["backtests"])


def _run_summary(row: BacktestRun) -> dict:
    return {"id": row.id, "strategy_id": row.strategy_id, "status": row.status,
            "progress": 100 if row.status in {"completed", "failed"} else 50 if row.status == "running" else 0,
            "universe": row.universe, "start_date": row.start_date.isoformat(),
            "end_date": row.end_date.isoformat(), "rebalance_frequency": row.rebalance_frequency,
            "error_message": row.error_message}


@router.post("/run", status_code=202)
def run(payload: BacktestRequest, db: Session = Depends(get_db)) -> dict:
    strategy = db.get(Strategy, payload.strategy_id)
    if strategy is None:
        raise HTTPException(404, "Strategy not found")
    universe = strategy.configuration_json.get("universe", {}).get("name", "custom")
    row = BacktestRun(
        strategy_id=strategy.id, universe=universe, start_date=payload.start_date,
        end_date=payload.end_date, rebalance_frequency=payload.rebalance_frequency,
        initial_capital=payload.initial_capital, execution_parameters=payload.model_dump(mode="json"),
        status="queued",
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
    result.update({"initial_capital": float(row.initial_capital),
                   "data_warnings": row.execution_parameters.get("data_warnings", [])})
    return result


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
               offset: int | None = Query(default=None, ge=0), db: Session = Depends(get_db)) -> dict:
    _get_run(db, run_id)
    actual_limit = limit or page_size
    actual_offset = offset if offset is not None else (page - 1) * actual_limit
    total = db.scalar(select(func.count()).select_from(Trade).where(Trade.backtest_run_id == run_id)) or 0
    rows = db.execute(select(Trade, Security.symbol).join(Security, Security.id == Trade.security_id)
        .where(Trade.backtest_run_id == run_id).order_by(Trade.trade_date, Trade.id)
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
