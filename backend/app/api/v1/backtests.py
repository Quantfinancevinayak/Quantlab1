from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.models import BacktestMetric, BacktestRun, DailyPortfolioReturn, Security, Trade
from app.schemas.backtest import BacktestDetail, BacktestRequest, BacktestRunResponse
from app.services.backtest_service import run_and_persist_backtest

router = APIRouter(prefix="/api/v1/backtests", tags=["backtests"])


def _metric_dict(metric: BacktestMetric | None) -> dict | None:
    if metric is None:
        return None
    return {
        "cagr": float(metric.cagr) if metric.cagr is not None else None,
        "sharpe": float(metric.sharpe) if metric.sharpe is not None else None,
        "sortino": float(metric.sortino) if metric.sortino is not None else None,
        "maximum_drawdown": float(metric.maximum_drawdown) if metric.maximum_drawdown is not None else None,
        "calmar": float(metric.calmar) if metric.calmar is not None else None,
        "volatility": float(metric.volatility) if metric.volatility is not None else None,
        "win_rate": float(metric.win_rate) if metric.win_rate is not None else None,
        "profit_factor": float(metric.profit_factor) if metric.profit_factor is not None else None,
        "turnover": float(metric.turnover) if metric.turnover is not None else None,
        "total_trades": metric.total_trades,
        "total_return": float(metric.total_return) if metric.total_return is not None else None,
    }


@router.post("/run", response_model=BacktestRunResponse, status_code=201)
def run(payload: BacktestRequest, db: Session = Depends(get_db)) -> BacktestRunResponse:
    try:
        run_record, warnings = run_and_persist_backtest(db, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return BacktestRunResponse(
        backtest_run_id=run_record.id,
        status=run_record.status,
        universe=run_record.universe,
        data_warnings=warnings,
    )


@router.get("")
def list_runs(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(100))
    return [
        {"id": row.id, "strategy_id": row.strategy_id, "status": row.status,
         "universe": row.universe, "start_date": row.start_date.isoformat(),
         "end_date": row.end_date.isoformat(), "rebalance_frequency": row.rebalance_frequency}
        for row in rows
    ]


@router.get("/{run_id}", response_model=BacktestDetail)
def get_run(run_id: int, db: Session = Depends(get_db)) -> BacktestDetail:
    row = db.get(BacktestRun, run_id)
    if row is None:
        raise HTTPException(404, "Backtest run not found")
    metric = db.scalar(select(BacktestMetric).where(BacktestMetric.backtest_run_id == run_id))
    return BacktestDetail(
        id=row.id, status=row.status, strategy_id=row.strategy_id, universe=row.universe,
        start_date=row.start_date, end_date=row.end_date,
        rebalance_frequency=row.rebalance_frequency, initial_capital=float(row.initial_capital),
        execution_parameters=row.execution_parameters, error_message=row.error_message,
        metrics=_metric_dict(metric),
    )


@router.get("/{run_id}/metrics")
def get_metrics(run_id: int, db: Session = Depends(get_db)) -> dict:
    if db.get(BacktestRun, run_id) is None:
        raise HTTPException(404, "Backtest run not found")
    metric = db.scalar(select(BacktestMetric).where(BacktestMetric.backtest_run_id == run_id))
    return _metric_dict(metric) or {}


@router.get("/{run_id}/equity-curve")
def get_equity_curve(run_id: int, db: Session = Depends(get_db)) -> list[dict]:
    if db.get(BacktestRun, run_id) is None:
        raise HTTPException(404, "Backtest run not found")
    rows = db.scalars(
        select(DailyPortfolioReturn)
        .where(DailyPortfolioReturn.backtest_run_id == run_id)
        .order_by(DailyPortfolioReturn.date)
    )
    return [
        {"date": row.date.isoformat(), "portfolio_return": float(row.portfolio_return),
         "benchmark_return": float(row.benchmark_return) if row.benchmark_return is not None else None,
         "portfolio_value": float(row.portfolio_value),
         "benchmark_value": float(row.benchmark_value) if row.benchmark_value is not None else None,
         "drawdown": float(row.drawdown)}
        for row in rows
    ]


@router.get("/{run_id}/trades")
def get_trades(run_id: int, db: Session = Depends(get_db)) -> list[dict]:
    if db.get(BacktestRun, run_id) is None:
        raise HTTPException(404, "Backtest run not found")
    rows = db.execute(
        select(Trade, Security.symbol)
        .join(Security, Security.id == Trade.security_id)
        .where(Trade.backtest_run_id == run_id)
        .order_by(Trade.trade_date, Trade.id)
    )
    return [
        {"date": trade.trade_date.isoformat(), "symbol": symbol, "side": trade.side,
         "reason": trade.reason, "quantity": float(trade.quantity),
         "reference_price": float(trade.reference_price), "execution_price": float(trade.execution_price),
         "gross_notional": float(trade.gross_notional), "total_costs": float(trade.total_costs),
         "realized_pnl": float(trade.realized_pnl) if trade.realized_pnl is not None else None,
         "cost_breakdown": trade.cost_breakdown}
        for trade, symbol in rows
    ]
