from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.models import Strategy
from app.schemas.strategy import StrategyDefinition

router = APIRouter(prefix="/api/v1/strategies", tags=["strategies"])


def _response(row: Strategy) -> dict:
    configuration = row.configuration_json
    return {
        "id": row.id, "name": row.name, "description": row.description,
        "universe": configuration.get("universe", {}), "configuration": configuration,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("")
def list_strategies(db: Session = Depends(get_db)) -> list[dict]:
    return [_response(row) for row in db.scalars(select(Strategy).order_by(Strategy.id.desc()))]


@router.post("", status_code=201)
def save_strategy(payload: StrategyDefinition, db: Session = Depends(get_db)) -> dict:
    configuration = payload.model_dump(mode="json")
    row = Strategy(name=payload.name, description=payload.description, configuration_json=configuration)
    db.add(row)
    db.commit()
    db.refresh(row)
    return _response(row)


@router.get("/{strategy_id}")
def get_strategy(strategy_id: int, db: Session = Depends(get_db)) -> dict:
    row = db.get(Strategy, strategy_id)
    if row is None:
        raise HTTPException(404, "Strategy not found")
    return _response(row)
