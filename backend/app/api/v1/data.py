from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.data.providers import YFinanceProvider
from app.schemas.data import (ImportJobResponse, ImportResponse, PriceDownloadRequest,
                              UniverseDownloadRequest)
from app.models import DataImport, Security
from app.services.constituent_import import import_constituents_csv
from app.services.data_status import get_data_status
from app.services.price_ingestion import update_security_prices
from app.services.price_csv_import import import_daily_prices_csv
from app.services.security_service import get_or_create_security
from app.services.security_master import import_security_master
from app.services.universe_service import seed_symbols

router = APIRouter(prefix="/api/v1/data", tags=["data"])


@router.post("/prices/import", response_model=ImportResponse)
async def import_prices_csv(request: Request, db: Session = Depends(get_db)) -> ImportResponse:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in {"text/csv", "application/csv", "text/plain"}:
        raise HTTPException(415, "Send CSV file content with Content-Type: text/csv")
    try:
        content = (await request.body()).decode("utf-8-sig")
        result = import_daily_prices_csv(db, content)
    except (UnicodeDecodeError, ValueError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return ImportResponse(
        import_id=result.id, status=result.status, records_seen=result.records_seen,
        records_written=result.records_written, details=result.details,
    )


@router.get("/securities")
def list_securities(
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict]:
    securities = db.scalars(
        select(Security).order_by(Security.exchange, Security.symbol).offset(offset).limit(limit)
    )
    return [
        {"id": s.id, "symbol": s.symbol, "company_name": s.company_name,
         "exchange": s.exchange, "isin": s.isin, "instrument_type": s.instrument_type}
        for s in securities
    ]


@router.get("/status")
def status(db: Session = Depends(get_db)) -> dict:
    return get_data_status(db)


@router.post("/download-universe", status_code=202, response_model=ImportJobResponse)
def download_universe(payload: UniverseDownloadRequest, db: Session = Depends(get_db)) -> ImportJobResponse:
    """Queue the bundled 498-symbol universe and benchmark for background ingestion."""
    if payload.end_date < payload.start_date:
        raise HTTPException(422, "end_date must be on or after start_date")
    symbols = seed_symbols()
    if payload.benchmark_symbol and payload.benchmark_symbol.strip():
        symbols.insert(0, payload.benchmark_symbol.strip().upper())
    symbols = list(dict.fromkeys(symbols))
    job = DataImport(
        import_type="price_download_batch", source="yfinance", status="queued",
        details={"symbols": symbols, "symbol_count": len(symbols),
                 "start_date": payload.start_date.isoformat(),
                 "end_date": payload.end_date.isoformat(), "processed_symbols": [],
                 "succeeded_symbols": [], "failed_symbols": [], "records_seen": 0,
                 "records_written": 0, "progress": 0},
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return ImportJobResponse(import_id=job.id, status=job.status, symbol_count=len(symbols))


@router.get("/imports/{import_id}")
def get_import_job(import_id: int, db: Session = Depends(get_db)) -> dict:
    job = db.get(DataImport, import_id)
    if job is None or job.import_type != "price_download_batch":
        raise HTTPException(404, "Price import job not found")
    details = job.details or {}
    return {"import_id": job.id, "status": job.status,
            "symbol_count": details.get("symbol_count", 0),
            "processed_symbols": len(details.get("processed_symbols", [])),
            "succeeded_symbols": len(details.get("succeeded_symbols", [])),
            "failed_symbol_count": len(details.get("failed_symbols", [])),
            "failed_symbols": details.get("failed_symbols", [])[:20],
            "current_symbol": details.get("current_symbol"),
            "progress": details.get("progress", 0),
            "records_written": details.get("records_written", 0),
            "start_date": details.get("start_date"), "end_date": details.get("end_date")}


@router.post("/constituents/import", response_model=ImportResponse)
async def import_constituents(request: Request, db: Session = Depends(get_db)) -> ImportResponse:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in {"text/csv", "application/csv", "text/plain"}:
        raise HTTPException(415, "Send the CSV file content with Content-Type: text/csv")
    try:
        content = (await request.body()).decode("utf-8-sig")
        result = import_constituents_csv(db, content)
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return ImportResponse(
        import_id=result.id,
        status=result.status,
        records_seen=result.records_seen,
        records_written=result.records_written,
        details=result.details,
    )


@router.post("/securities/import", response_model=ImportResponse)
async def import_securities(request: Request, db: Session = Depends(get_db)) -> ImportResponse:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in {"text/csv", "application/csv", "text/plain"}:
        raise HTTPException(415, "Send the CSV file content with Content-Type: text/csv")
    try:
        content = (await request.body()).decode("utf-8-sig")
        result = import_security_master(db, content)
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return ImportResponse(
        import_id=result.id,
        status=result.status,
        records_seen=result.records_seen,
        records_written=result.records_written,
        details=result.details,
    )


@router.post("/download", response_model=list[ImportResponse])
def download_prices(payload: PriceDownloadRequest, db: Session = Depends(get_db)) -> list[ImportResponse]:
    if payload.end_date and payload.end_date < payload.start_date:
        raise HTTPException(422, "end_date must be on or after start_date")
    provider = YFinanceProvider()
    results = []
    for raw_symbol in payload.symbols:
        symbol = raw_symbol.strip().upper()
        if not symbol:
            continue
        security = get_or_create_security(db, symbol)
        db.commit()
        try:
            result = update_security_prices(
                db, security, provider, payload.start_date, payload.end_date or date.today()
            )
        except Exception as exc:
            raise HTTPException(502, f"Price download failed for {symbol}: {exc}") from exc
        results.append(
            ImportResponse(
                import_id=result.id,
                status=result.status,
                records_seen=result.records_seen,
                records_written=result.records_written,
                details=result.details,
            )
        )
    if not results:
        raise HTTPException(422, "At least one non-empty symbol is required")
    return results
