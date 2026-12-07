import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.core import get_settings
from app.schemas.data import ImportResponse
from app.models import Security
from app.services.constituent_import import import_constituents_csv
from app.services.data_status import get_data_status
from app.services.price_csv_import import import_daily_prices_csv
from app.services.security_master import import_security_master

router = APIRouter(prefix="/api/v1/data", tags=["data"])


def require_data_admin(request: Request) -> None:
    """Keep provider downloads and database imports out of the public UI/API."""
    expected = get_settings().data_admin_token
    supplied = request.headers.get("x-data-admin-token", "")
    if not expected or not secrets.compare_digest(supplied, expected):
        raise HTTPException(403, "Market-data writes are operator-only. Use the ingestion CLI.")


@router.post("/prices/import", response_model=ImportResponse)
async def import_prices_csv(request: Request, db: Session = Depends(get_db)) -> ImportResponse:
    require_data_admin(request)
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


@router.post("/constituents/import", response_model=ImportResponse)
async def import_constituents(request: Request, db: Session = Depends(get_db)) -> ImportResponse:
    require_data_admin(request)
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
    require_data_admin(request)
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
