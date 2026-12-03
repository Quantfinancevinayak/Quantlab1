from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.models import Strategy
from app.schemas.strategy import StrategyDefinition
from app.schemas.strategy_api import SavedStrategy, StrategySummary

router = APIRouter(prefix="/api/v1/strategies", tags=["strategies"])


def _saved(row: Strategy) -> SavedStrategy:
    return SavedStrategy(
        id=row.id,
        configuration=StrategyDefinition.model_validate(row.configuration_json),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.post("", response_model=SavedStrategy, status_code=201)
def create_strategy(config: StrategyDefinition, db: Session = Depends(get_db)) -> SavedStrategy:
    row = Strategy(
        name=config.name,
        description=config.description,
        configuration_json=config.model_dump(mode="json"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _saved(row)


@router.get("", response_model=list[StrategySummary])
def list_strategies(db: Session = Depends(get_db)) -> list[StrategySummary]:
    rows = db.scalars(select(Strategy).order_by(Strategy.updated_at.desc(), Strategy.id.desc()))
    return [StrategySummary(id=row.id, name=row.name, description=row.description, updated_at=row.updated_at) for row in rows]


@router.get("/{strategy_id}", response_model=SavedStrategy)
def get_strategy(strategy_id: int, db: Session = Depends(get_db)) -> SavedStrategy:
    row = db.get(Strategy, strategy_id)
    if row is None:
        raise HTTPException(404, "Strategy not found")
    return _saved(row)


@router.put("/{strategy_id}", response_model=SavedStrategy)
def update_strategy(strategy_id: int, config: StrategyDefinition, db: Session = Depends(get_db)) -> SavedStrategy:
    row = db.get(Strategy, strategy_id)
    if row is None:
        raise HTTPException(404, "Strategy not found")
    row.name = config.name
    row.description = config.description
    row.configuration_json = config.model_dump(mode="json")
    db.commit()
    db.refresh(row)
    return _saved(row)


@router.delete("/{strategy_id}", status_code=204)
def delete_strategy(strategy_id: int, db: Session = Depends(get_db)) -> None:
    row = db.get(Strategy, strategy_id)
    if row is None:
        raise HTTPException(404, "Strategy not found")
    db.delete(row)
    db.commit()
