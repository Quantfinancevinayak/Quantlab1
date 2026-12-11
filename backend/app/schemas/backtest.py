from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.strategy import UniverseSelection


class TransactionCostConfig(BaseModel):
    """Illustrative NSE cash-delivery assumptions; override for a broker/order route."""

    model_config = ConfigDict(extra="forbid")
    brokerage_bps: float = Field(default=3.0, ge=0)
    brokerage_cap_rupees: float | None = Field(default=20.0, ge=0)
    stt_buy_bps: float = Field(default=10.0, ge=0)
    stt_sell_bps: float = Field(default=10.0, ge=0)
    exchange_bps: float = Field(default=0.307, ge=0)
    sebi_bps: float = Field(default=0.01, ge=0)
    gst_rate: float = Field(default=0.18, ge=0, le=1)
    stamp_duty_buy_bps: float = Field(default=1.5, ge=0)
    slippage_bps: float = Field(default=5.0, ge=0)


class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy_id: int = Field(gt=0)
    start_date: date
    end_date: date
    initial_capital: float = Field(default=100_000, gt=0)
    rebalance_frequency: Literal["quarterly", "semiannual"] = "quarterly"
    allocation_method: Literal["equal_weight", "inverse_volatility", "volatility_weighted"] = "equal_weight"
    maximum_holdings: int | None = Field(default=None, gt=0)
    maximum_stock_weight: float = Field(default=1.0, gt=0, le=1)
    cash_allocation: float = Field(default=0.0, ge=0, lt=1)
    volatility_lookback: int = Field(default=20, ge=2, le=252)
    benchmark_symbol: str | None = None
    allow_fractional_shares: bool = False
    prices_split_adjusted: bool = True
    liquidate_at_end: bool = False
    persist_daily_positions: bool = False
    transaction_costs: TransactionCostConfig = Field(default_factory=TransactionCostConfig)

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class BacktestPreflightRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    universe: UniverseSelection
    start_date: date
    end_date: date
    rebalance_frequency: Literal["quarterly", "semiannual"] = "quarterly"
    benchmark_symbol: str | None = None

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class MonteCarloRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    simulations: int = Field(default=5000, ge=100, le=5000)
    horizon_days: int = Field(default=1260, ge=20, le=2520)
    block_length: int | None = Field(default=None, ge=2, le=252)
    seed: int | None = Field(default=None, ge=0, le=2**32 - 1)


class BacktestRunResponse(BaseModel):
    backtest_run_id: int
    status: str
    universe: str
    data_warnings: list[str] = Field(default_factory=list)


class BacktestDetail(BaseModel):
    id: int
    status: str
    strategy_id: int
    universe: str
    start_date: date
    end_date: date
    rebalance_frequency: str
    initial_capital: float
    execution_parameters: dict
    error_message: str | None
    metrics: dict | None
