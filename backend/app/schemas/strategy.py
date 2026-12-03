"""Versioned strategy-builder request schemas."""

from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.research.indicators import INDICATORS


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IndicatorOperand(StrictSchema):
    type: Literal["indicator"]
    name: str
    parameters: dict[str, str | int | float] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def supported_indicator(cls, value: str) -> str:
        key = value.strip().upper()
        if key not in INDICATORS:
            raise ValueError(f"Unsupported indicator: {value}")
        return key

    @model_validator(mode="after")
    def supported_parameters(self):
        allowed = set(INDICATORS[self.name][1])
        unknown = set(self.parameters) - allowed
        if unknown:
            raise ValueError(f"Unsupported {self.name} parameters: {', '.join(sorted(unknown))}")
        return self


class PriceOperand(StrictSchema):
    type: Literal["price"]
    field: Literal["open", "high", "low", "close", "adjusted_close", "volume"]


class ConstantOperand(StrictSchema):
    type: Literal["constant"]
    value: float


Operand = Annotated[
    IndicatorOperand | PriceOperand | ConstantOperand,
    Field(discriminator="type"),
]


class Comparison(str, Enum):
    GREATER = ">"
    GREATER_EQUAL = ">="
    LESS = "<"
    LESS_EQUAL = "<="
    EQUAL = "=="
    CROSSES_ABOVE = "crosses_above"
    CROSSES_BELOW = "crosses_below"


class Logic(str, Enum):
    AND = "AND"
    OR = "OR"


class Condition(StrictSchema):
    left: Operand
    operator: Comparison
    right: Operand


class RuleSet(StrictSchema):
    logic: Logic = Logic.AND
    conditions: list[Condition] = Field(min_length=1, max_length=50)


class UniverseSelection(StrictSchema):
    name: str = "NIFTY500_USER_SEED"
    version: str = "user-seed-498-v1"
    mode: Literal["point_in_time", "current_constituents", "custom"] = "current_constituents"
    symbols: list[str] = Field(default_factory=list, max_length=1000)
    survivorship_biased: bool = True
    completeness: Literal["verified", "incomplete_user_seed", "unknown"] = "unknown"

    @model_validator(mode="after")
    def clarify_universe_mode(self):
        if self.name == "NIFTY500_USER_SEED" and self.mode != "current_constituents":
            raise ValueError("NIFTY500_USER_SEED is a current-only universe")
        if self.mode == "point_in_time" and self.survivorship_biased:
            raise ValueError("Point-in-time membership cannot be marked survivorship-biased")
        if self.mode == "custom" and not self.symbols:
            raise ValueError("Custom universe requires at least one symbol")
        if self.mode == "current_constituents":
            self.survivorship_biased = True
        if self.name == "NIFTY500_USER_SEED":
            if self.version != "user-seed-498-v1":
                raise ValueError("Unknown NIFTY500_USER_SEED version")
            self.completeness = "incomplete_user_seed"
            self.survivorship_biased = True
        elif self.completeness == "incomplete_user_seed":
            self.completeness = "unknown"
        return self


class StrategyDefinition(StrictSchema):
    schema_version: Literal["1.0"] = "1.0"
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    universe: UniverseSelection = Field(default_factory=UniverseSelection)
    entry: RuleSet
    exit: RuleSet
