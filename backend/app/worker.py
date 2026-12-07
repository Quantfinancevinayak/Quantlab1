"""Single-process, database-backed worker for durable backtest jobs."""

import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update

from app.db.session import SessionLocal
from app.models import BacktestRun, HistoricalPrice, IndexConstituent, Security, Strategy
from app.schemas.backtest import BacktestRequest
from app.schemas.strategy import StrategyDefinition
from app.services.backtest_service import _strategy_lookback, run_and_persist_backtest
from app.services.security_service import get_or_create_security
from app.services.universe_service import resolve_universe

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("quantlab.backtest_worker")
POLL_SECONDS = 2


def ensure_job_data(session, payload: BacktestRequest) -> None:
    """Validate that separately ingested prices exist; backtests never call market providers."""
    strategy_row = session.get(Strategy, payload.strategy_id)
    if strategy_row is None:
        raise ValueError(f"Strategy {payload.strategy_id} does not exist")
    strategy = StrategyDefinition.model_validate(strategy_row.configuration_json)
    selection = strategy.universe
    if selection.mode == "point_in_time":
        symbols = set(session.scalars(
            select(Security.symbol).join(IndexConstituent, IndexConstituent.security_id == Security.id)
            .where(IndexConstituent.index_name == selection.name,
                   IndexConstituent.valid_from <= payload.end_date,
                   or_(IndexConstituent.valid_to.is_(None), IndexConstituent.valid_to >= payload.start_date))
        ))
    else:
        symbols = set(resolve_universe(selection).symbols)
    if payload.benchmark_symbol:
        symbols.add(payload.benchmark_symbol.strip().upper())
    if not symbols:
        raise ValueError("The selected universe contains no securities to backtest")

    securities = {symbol: get_or_create_security(session, symbol) for symbol in sorted(symbols)}
    # Keep the resolved security master even if price validation below fails. This
    # lets the separate ingestion API populate prices for the same symbols later.
    session.commit()
    data_start = payload.start_date - timedelta(days=max(_strategy_lookback(strategy) * 3, 365))
    available = set(session.scalars(select(HistoricalPrice.security_id).where(
        HistoricalPrice.security_id.in_([security.id for security in securities.values()]),
        HistoricalPrice.date >= data_start, HistoricalPrice.date <= payload.end_date).distinct()))
    if not available:
        raise RuntimeError("No stored historical prices cover this backtest. Ask the workspace operator to load the research dataset.")


def recover_interrupted_jobs() -> None:
    """Requeue jobs left running by a worker/container restart.

    Compose runs one worker replica. If scaling workers, use a lease/heartbeat
    before enabling this recovery step to avoid reclaiming a live job.
    """
    with SessionLocal.begin() as session:
        session.execute(
            update(BacktestRun)
            .where(BacktestRun.status == "running")
            .values(status="queued", error_message=None, finished_at=None)
        )


def claim_job() -> BacktestRun | None:
    with SessionLocal() as session:
        job = session.scalar(
            select(BacktestRun)
            .where(BacktestRun.status == "queued")
            .order_by(BacktestRun.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            return None
        job.status = "running"
        job.error_message = None
        session.commit()
        session.expunge(job)
        return job


def execute_job(job: BacktestRun) -> None:
    try:
        payload = BacktestRequest.model_validate(job.execution_parameters)
        with SessionLocal() as session:
            attached_job = session.get(BacktestRun, job.id)
            if attached_job is None:
                return
            ensure_job_data(session, payload)
            run_and_persist_backtest(session, payload, run=attached_job)
    except Exception as exc:
        logger.exception("Backtest job %s failed", job.id)
        with SessionLocal.begin() as session:
            failed = session.get(BacktestRun, job.id)
            if failed is not None and failed.status not in {"completed", "failed"}:
                failed.status = "failed"
                failed.error_message = str(exc)[:2000]
                failed.finished_at = datetime.now(timezone.utc)


def main() -> None:
    recover_interrupted_jobs()
    logger.info("Backtest worker started")
    while True:
        job = claim_job()
        if job is None:
            time.sleep(POLL_SECONDS)
            continue
        logger.info("Processing backtest job %s", job.id)
        execute_job(job)


if __name__ == "__main__":
    main()
