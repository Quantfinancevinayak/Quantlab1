from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.models import ValidationRun
from app.schemas.validation import (
    CPCVRequest,
    DSRRequest,
    PBORequest,
    ParameterSensitivityRequest,
    PurgedCVRequest,
    TimeSeriesCVRequest,
    WalkForwardRequest,
)
from app.services import validation_service

router = APIRouter(prefix="/api/v1/validation", tags=["validation"])


@router.post("/walk-forward", status_code=201)
def walk_forward(payload: WalkForwardRequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_walk_forward, payload, db)


@router.post("/timeseries-cv", status_code=201)
def timeseries_cv(payload: TimeSeriesCVRequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_timeseries_cv, payload, db)


@router.post("/purged-cv", status_code=201)
def purged_cv(payload: PurgedCVRequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_purged_cv, payload, db)


@router.post("/cpcv", status_code=201)
def cpcv(payload: CPCVRequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_cpcv, payload, db)


@router.post("/pbo", status_code=201)
def pbo(payload: PBORequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_pbo, payload, db)


@router.post("/dsr", status_code=201)
def dsr(payload: DSRRequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_dsr, payload, db)


@router.post("/parameter-sensitivity", status_code=201)
def parameter_sensitivity(payload: ParameterSensitivityRequest, db: Session = Depends(get_db)) -> dict:
    return _execute(validation_service.execute_sensitivity, payload, db)


@router.get("")
def list_validation_runs(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(ValidationRun).order_by(ValidationRun.id.desc()).limit(100))
    return [_record(row) for row in rows]


@router.get("/{validation_run_id}")
def get_validation_run(validation_run_id: int, db: Session = Depends(get_db)) -> dict:
    row = db.get(ValidationRun, validation_run_id)
    if row is None:
        raise HTTPException(404, "Validation run not found")
    return _record(row, include_results=True)


def _execute(operation, payload, db: Session) -> dict:
    try:
        return _record(operation(db, payload), include_results=True)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


def _record(row: ValidationRun, include_results: bool = False) -> dict:
    result = {
        "id": row.id,
        "backtest_run_id": row.backtest_run_id,
        "validation_method": row.validation_method,
        "configuration": row.configuration_json,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if include_results:
        result["results"] = row.results_json
    return result
