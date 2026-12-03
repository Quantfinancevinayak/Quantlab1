from datetime import datetime

from pydantic import BaseModel

from app.schemas.strategy import StrategyDefinition


class SavedStrategy(BaseModel):
    id: int
    configuration: StrategyDefinition
    created_at: datetime
    updated_at: datetime


class StrategySummary(BaseModel):
    id: int
    name: str
    description: str
    updated_at: datetime
