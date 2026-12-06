"""Background worker for bulk yfinance price imports."""

import logging
import time
from datetime import date, datetime, timezone

from sqlalchemy import func, select

from app.data.providers import YFinanceProvider
from app.db.session import SessionLocal
from app.models import DataImport, HistoricalPrice
from app.services.price_ingestion import update_security_prices
from app.services.security_service import get_or_create_security

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("quantlab.data_worker")
POLL_SECONDS = 3
JOB_TYPE = "price_download_batch"


def recover_interrupted_imports() -> None:
    with SessionLocal.begin() as session:
        jobs = session.scalars(select(DataImport).where(
            DataImport.import_type == JOB_TYPE, DataImport.status == "running"
        ))
        for job in jobs:
            details = dict(job.details or {})
            failed = {item["symbol"] for item in details.get("failed_symbols", [])}
            details["processed_symbols"] = [
                symbol for symbol in details.get("processed_symbols", []) if symbol not in failed
            ]
            details["failed_symbols"] = []
            details["current_symbol"] = None
            job.details = details
            job.status = "queued"


def claim_import() -> int | None:
    with SessionLocal.begin() as session:
        job = session.scalar(select(DataImport).where(
            DataImport.import_type == JOB_TYPE, DataImport.status == "queued"
        ).order_by(DataImport.id).with_for_update(skip_locked=True).limit(1))
        if job is None:
            return None
        job.status = "running"
        details = dict(job.details or {})
        details["current_symbol"] = None
        job.details = details
        return job.id


def _symbol_coverage(session, security_id: int, start: date, end: date) -> tuple[date | None, date | None]:
    return session.execute(select(
        func.min(HistoricalPrice.date), func.max(HistoricalPrice.date)
    ).where(HistoricalPrice.security_id == security_id)).one()


def execute_import(job_id: int, provider=None) -> None:
    provider = provider or YFinanceProvider()
    with SessionLocal() as session:
        job = session.get(DataImport, job_id)
        if job is None:
            return
        details = dict(job.details or {})
    symbols = details["symbols"]
    if "^NSEI" in symbols:
        symbols = ["^NSEI", *(symbol for symbol in symbols if symbol != "^NSEI")]
    start = date.fromisoformat(details["start_date"])
    end = date.fromisoformat(details["end_date"])
    processed = set(details.get("processed_symbols", []))
    successes = set(details.get("succeeded_symbols", []))
    failures = {item["symbol"]: item["error"] for item in details.get("failed_symbols", [])}
    records_seen = int(details.get("records_seen", 0))
    records_written = int(details.get("records_written", 0))

    for symbol in symbols:
        if symbol in processed:
            continue
        with SessionLocal.begin() as session:
            job = session.get(DataImport, job_id)
            if job is not None:
                job.details = {**(job.details or {}), "current_symbol": symbol}
        try:
            with SessionLocal() as session:
                security = get_or_create_security(session, symbol)
                session.commit()
                first, last = _symbol_coverage(session, security.id, start, end)
                covered = first is not None and first <= start and last is not None and last >= end
                if covered:
                    seen = written = 0
                else:
                    record = update_security_prices(
                        session, security, provider, start, end,
                        force_range=first is None or first > start,
                    )
                    seen, written = record.records_seen, record.records_written
                    if record.details.get("price_rows", 0) == 0:
                        raise RuntimeError("provider returned no daily prices for the requested period")
            successes.add(symbol)
            failures.pop(symbol, None)
            records_seen += seen
            records_written += written
        except Exception as exc:
            error_message = str(getattr(exc, "orig", exc)).splitlines()[0][:500]
            failures[symbol] = error_message
            logger.warning("Price import failed for %s: %s", symbol, error_message[:250])
        processed.add(symbol)
        with SessionLocal.begin() as session:
            job = session.get(DataImport, job_id)
            if job is None:
                return
            pending = next((item for item in symbols if item not in processed), None)
            job.details = {
                **(job.details or {}),
                "processed_symbols": sorted(processed),
                "succeeded_symbols": sorted(successes),
                "failed_symbols": [{"symbol": key, "error": value} for key, value in sorted(failures.items())],
                "current_symbol": pending,
                "records_seen": records_seen,
                "records_written": records_written,
                "progress": int(len(processed) * 100 / len(symbols)),
            }

    with SessionLocal.begin() as session:
        job = session.get(DataImport, job_id)
        if job is None:
            return
        if len(failures) == len(symbols):
            job.status = "failed"
        elif failures:
            job.status = "partial"
        else:
            job.status = "succeeded"
        job.details = {**(job.details or {}), "current_symbol": None, "progress": 100}
        job.finished_at = datetime.now(timezone.utc)


def main() -> None:
    recover_interrupted_imports()
    logger.info("Bulk price ingestion worker started")
    while True:
        job_id = claim_import()
        if job_id is None:
            time.sleep(POLL_SECONDS)
            continue
        try:
            execute_import(job_id)
        except Exception:
            logger.exception("Bulk price import job %s failed unexpectedly", job_id)
            with SessionLocal.begin() as session:
                job = session.get(DataImport, job_id)
                if job is not None:
                    job.status = "failed"
                    job.finished_at = datetime.now(timezone.utc)


if __name__ == "__main__":
    main()
