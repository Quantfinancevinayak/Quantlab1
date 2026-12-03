from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.data.providers import YFinanceProvider
from app.schemas.data import ImportResponse, PriceDownloadRequest
from app.models import Security
from app.services.constituent_import import import_constituents_csv
from app.services.data_status import get_data_status
from app.services.price_ingestion import update_security_prices
from app.services.security_service import get_or_create_security
from app.services.security_master import import_security_master

router = APIRouter(prefix="/api/v1/data", tags=["data"])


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
